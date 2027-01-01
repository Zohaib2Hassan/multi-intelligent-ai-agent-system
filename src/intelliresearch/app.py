"""A small local web app. It listens only on this computer and keeps the API key out of the page."""
from __future__ import annotations

import base64
import json
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote

from . import demo, improve, outputs, projects, providers, search
from .agents import FILE_AGENTS, IMPROVABLE, REPORT_AGENTS, SEARCH_AGENTS, Metered, add_specialist, record_report, set_paused, specialists
from .board import Board
from .broker import Broker
from .files import Files
from .formats import MAX_FILE
from .llm import ChatLLM, ClaudeLLM, LLMError
from .report import CSS, render
from .roles import ROLES, check_role
from .sources import fetch, html_text, look_up, pdf_text
from .store import Store
from .swarm import quick_answer, research, write
from .team import ask_team

PAGE = Path(__file__).with_name("app.html")
SYSTEM_PAGE = Path(__file__).with_name("system.html")
FILES_PAGE = Path(__file__).with_name("files.html")
PROJECTS_PAGE = Path(__file__).with_name("projects.html")
EXAMPLE = Path(__file__).parents[2] / "examples/python-upgrade/report.html"
TYPES = {".txt", ".md", ".html", ".htm", ".pdf"}
MAX_BODY, MAX_FILES, MAX_QUESTION = 20_000_000, 20, 1000
CSP = "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'self'; base-uri 'none'; form-action 'none'"
PAGE_CSP = CSP + "; script-src 'unsafe-inline'; connect-src 'self'; frame-src 'self'"


def load_key() -> None:
    """On Windows, find saved keys even if this window was opened before they were saved."""
    if os.name != "nt" or os.environ.get("IR_BASE_URL"):
        return
    import winreg
    for name in [p[2] for p in providers.PROVIDERS.values()] + ["TAVILY_API_KEY"]:
        if os.environ.get(name):
            continue
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
                os.environ[name] = str(winreg.QueryValueEx(key, name)[0]).strip()
        except OSError:
            pass


def read_question(data) -> str:
    question = data.get("question") if isinstance(data, dict) else None
    if not isinstance(question, str) or not question.strip():
        raise ValueError("Please type a question.")
    if len(question) > MAX_QUESTION:
        raise ValueError(f"The question is too long. Use at most {MAX_QUESTION} characters.")
    return question.strip()


def read_request(data) -> tuple[str, dict[str, str]]:
    """Check what the page sent. Raises ValueError with a message for the user."""
    question = read_question(data)
    files = data.get("files")
    if not isinstance(files, list) or not files:
        raise ValueError("Please add at least one document.")
    if len(files) > MAX_FILES:
        raise ValueError(f"Please add at most {MAX_FILES} documents.")
    documents: dict[str, str] = {}
    for item in files:
        if not isinstance(item, dict) or not all(isinstance(item.get(k), str) for k in ("name", "text")):
            raise ValueError("A document could not be read.")
        name, text = item["name"], item["text"]
        suffix = Path(name).suffix.lower()
        web = item.get("web") is True   # already turned into plain text by /fetch
        if not web and suffix not in TYPES:
            raise ValueError(f"{name}: only .txt, .md, .html and .pdf files work.")
        if suffix == ".pdf" and not web:
            try:
                text = pdf_text(base64.b64decode(text, validate=True))
            except ValueError as exc:
                raise ValueError(f"{name}: {exc}") from exc
        elif not web and suffix in {".html", ".htm"}:
            text = html_text(text)
        if not text.strip():
            raise ValueError(f"{name} is empty.")
        if name in documents:
            raise ValueError(f"Two documents are called {name}. Please rename one.")
        documents[name] = text
    return question, documents


def save_key(name: str, value: str) -> None:
    """Keep a key where load_key looks: the person's own Windows settings. Elsewhere it lasts until the app closes."""
    if os.name == "nt":
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as key:
            if value:
                winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)
            else:
                try:
                    winreg.DeleteValue(key, name)
                except FileNotFoundError:
                    pass
    if value:
        os.environ[name] = value
    else:
        os.environ.pop(name, None)


class App:
    """One research job at a time, so a free model key is not overloaded."""

    def __init__(self, out: Path, make_llm=ChatLLM.from_env):
        self.out, self.make_llm = out, make_llm
        self.lock = threading.Lock()
        self.job: dict = {"state": "idle"}
        self.task: dict = {"state": "idle", "text": ""}   # a test of a change, or a model check
        self.store = Store(out / "system.db")
        self.files = Files(out / "files", self.store)
        self.files.key = "" if os.environ.get("IR_BASE_URL") else os.environ.get("GEMINI_API_KEY", "")
        self.listeners = threading.BoundedSemaphore(8)   # live pages open at once
        self.reports: dict[str, str] = {}
        if EXAMPLE.is_file():
            self.reports["example"] = EXAMPLE.read_text(encoding="utf-8")

    def saved(self) -> list[dict]:
        """Reports on disk, newest first."""
        found = []
        for file in self.out.glob("*/report.html"):
            try:
                board = json.loads((file.parent / "blackboard.json").read_text(encoding="utf-8"))
                found.append((file.stat().st_mtime, file.parent.name, str(board["task_instruction"])))
            except (OSError, ValueError, KeyError, TypeError):
                continue
        return [{"id": name, "question": question, "time": time.strftime("%d %b %Y, %H:%M", time.localtime(when))}
                for when, name, question in sorted(found, reverse=True)[:30]]

    def report(self, name: str) -> str | None:
        file = self.out / name / "report.html"
        html = self.reports.get(name) or (file.read_text(encoding="utf-8") if file.is_file() else None)
        # Older reports get today's look. Their files are not changed.
        return html and re.sub(r"<style>.*?</style>", lambda m: f"<style>{CSS}</style>", html, count=1, flags=re.DOTALL)

    def llm(self):
        """The AI chosen in the app. Without a choice, the one set up on this computer."""
        chosen = self.store.setting("ai_model", "")
        return providers.client(chosen) if chosen in providers.CHOICES and chosen else self.make_llm()

    def quick_llm(self):
        """Short questions normally take a second or two, so retry a request that hangs instead of waiting a minute."""
        llm = self.llm()
        llm.timeout = 15
        return llm

    def follow_up(self, name: str, question: str, role: str = "") -> dict:
        """Answer from the checked claims of one report. The output gate checks each sentence again."""
        folder = EXAMPLE.parent if name == "example" else self.out / name
        file = folder / "blackboard.json"
        if not re.fullmatch(r"[\w-]+", name) or not file.is_file():
            raise ValueError("That report was not found.")
        result = write(Board.load_checked(file, question), Metered(self.quick_llm(), self.store, "follow-up"), role=role)
        return {"sentences": [s for section in result.sections for s in section["sentences"]],
                "removed": len(result.dropped)}

    def ready(self) -> bool:
        try:
            self.llm()
            return True
        except LLMError:
            return False

    def start(self, question: str, documents: dict[str, str], llm, notice: str = "", role: str = "") -> bool:
        with self.lock:
            if self.job["state"] == "running":
                return False
            self.job = {"state": "running", "step": "plan"}
        threading.Thread(target=self._run, args=(question, documents, llm, notice, role), daemon=True).start()
        return True

    def _run(self, question, documents, llm, notice, role) -> None:
        try:
            name = time.strftime("app-%Y%m%d-%H%M%S")
            real = not notice   # the demo's scripted replies must not count as real work
            job, _ = self._report(name, question, documents, Metered(llm, self.store, name) if real else llm, notice, role)
            self.job = job
        except (LLMError, ValueError, OSError) as exc:
            self.job = {"state": "failed", "error": str(exc)}
        except Exception as exc:   # the page must never wait forever
            print(f"Unexpected error: {exc!r}", file=sys.stderr)
            self.job = {"state": "failed", "error": "Something went wrong. Details are in the black window."}

    def _report(self, name, question, documents, llm, notice="", role="", found=()) -> tuple[dict, object]:
        """Research, save and record one report. Returns what the page needs, and the result."""
        result = research(question, documents, llm, on_step=lambda s: self.job.update(step=s), role=role, note=search.GUIDANCE if found else "")
        folder = self.out / name
        result.board.save(folder / "blackboard.json")
        (folder / "report.html").write_text(render(result, notice, {f.name: f.url for f in found}), encoding="utf-8")
        if not notice:
            try:
                record_report(self.store, name, result, search.facts_about(found))
            except sqlite3.Error as exc:   # the report itself is safe
                print(f"The agents' record could not be saved: {exc}", file=sys.stderr)
        board = result.board
        return {"state": "done", "report": name, "passed": len(board.admitted()),
                        "rejected": len(board.rejected()),
                        "second": sum(bool(e.repairs) for e in board.admitted()), "removed": len(result.dropped),
                        "unread": len(board.gaps()), "folder": str(folder.resolve())}, result

    def start_search(self, question: str, role: str = "") -> bool:
        llm = self.quick_llm()
        llm.timeout = 45
        with self.lock:
            if self.job["state"] == "running":
                return False
            self.job = {"state": "running", "step": "search", "search": True}
        threading.Thread(target=self._search, args=(question, llm, role), daemon=True).start()
        return True

    def _search(self, question: str, llm, role: str) -> None:
        """One question: decide, search, check with the normal report agents, and answer with links."""
        try:
            name, store = time.strftime("web-%Y%m%d-%H%M%S"), self.store
            ask = Metered(llm, store, name)
            plan = search.route(question, ask)
            if not plan["searches"]:
                self.job = {"state": "done", "search": True, "note": "", "quick": quick_answer(question, ask)}
                return
            store.event("Searching: " + ", ".join(f"{s['query']} in {s['source']}" for s in plan["searches"]) + ".", "TASK_CREATED")
            wait = search.start_google(question, store, name) if search.google_on(store) else lambda: None
            found, failed = search.gather(question, plan, store, name)
            job: dict = {"state": "done", "search": True, "failed": failed}
            sections = []
            if found:
                report, result = self._report(name, question, {f.name: f.text for f in found}, ask, role=role, found=found)
                board, sections = result.board, result.sections
                claims = {e.id: e for e in board.admitted()}
                cited = [claims[c].document for s in sections for t in s["sentences"] for c in t["cites"]]
                order = list(dict.fromkeys(cited)) + [f.name for f in found if f.name not in cited]
                number, by_name = {n: i for i, n in enumerate(order, 1)}, {f.name: f for f in found}
                job |= report | {
                    "sections": [{"heading": s["heading"], "sentences": [
                        {"text": t["text"], "cites": list(dict.fromkeys(number[claims[c].document] for c in t["cites"]))}
                        for t in s["sentences"]]} for s in sections],
                    "sources": [{"title": by_name[n].title, "url": by_name[n].url, "site": by_name[n].site, "published": by_name[n].published,
                                 "used": n in cited} for n in order],
                    "disagree": [[[e.content, by_name[e.document].name], [claims[o].content, by_name[claims[o].document].name]] for e in claims.values() for o in e.contradicts if o in claims and e.id < o]}
                search.remember(store, name, question, plan, found, len(claims))
            if not sections:
                job["note"] = "The sources did not prove an answer." if found else "No source could be read."
                job["quick"] = quick_answer(question, ask)
            job["google"] = wait()
            job["no_google"] = search.google_on(store) and not job["google"]
            self.job = job
        except (LLMError, ValueError, OSError) as exc:
            self.job = {"state": "failed", "error": str(exc)}
        except Exception as exc:   # the page must never wait forever
            print(f"Unexpected error: {exc!r}", file=sys.stderr)
            self.job = {"state": "failed", "error": "Something went wrong. Details are in the black window."}

    def work(self, text: str, job) -> None:
        """Run one slow admin task in the background. job returns {"text": ...}."""
        with self.lock:
            if self.task["state"] == "running" or self.job["state"] == "running":
                raise ValueError("The agents are busy. Please wait until they finish.")
            self.task = {"state": "running", "text": text}

        def run():
            try:
                self.task = {"state": "done", "text": job()["text"]}
            except (LLMError, ValueError, OSError) as exc:
                self.task = {"state": "failed", "text": str(exc)}
                self.store.event(f"Not finished: {exc}", "SYSTEM_ALERT")
            except Exception as exc:
                print(f"Unexpected error: {exc!r}", file=sys.stderr)
                self.task = {"state": "failed", "text": "Something went wrong. Details are in the black window."}
        threading.Thread(target=run, daemon=True).start()

    def health(self) -> dict:
        """A quick check for people and monitoring tools. It makes no AI request."""
        try:
            queue = {r["status"]: r["n"] for r in self.store.rows("select status, count(*) n from messages group by status")}
            database = True
        except (sqlite3.Error, ValueError, OSError):
            queue, database = {}, False
        ready = self.ready()
        return {"ok": database and ready, "database": database, "ai_key": ready,
                "queued": queue.get("queued", 0) + queue.get("working", 0), "dead": queue.get("dead", 0)}

    def system(self) -> dict:
        """Everything the control page shows. All numbers come from recorded calls."""
        store, people = self.store, specialists(self.store)
        used = {r["agent"]: r for r in store.rows(
            "select agent, count(*) calls, sum(error<>'') failed, avg(seconds) seconds, sum(tokens) tokens, max(at) last "
            "from calls group by agent")}
        try:
            default = str(getattr(self.make_llm(), "model", ""))
        except LLMError:
            default = ""
        paused = store.paused()
        waiting = {r["agent"] for r in store.rows("select agent from proposals where state='waiting'")}
        agents = []
        for i, (name, job, tools, ai) in REPORT_AGENTS.items():
            agents.append({"id": i, "name": name, "job": job, "tools": tools, "ai": ai, "group": "report"})
        for i, (name, job, tools) in SEARCH_AGENTS.items():
            off = {"find-web": "Needs TAVILY_API_KEY", "google": "Off"}.get(i, "")
            off = "" if (i == "find-web" and "web" in search.available()) or (i == "google" and search.google_on(store)) else off
            agents.append({"id": i, "name": name, "job": job, "tools": tools, "ai": False, "group": "search", "off": off})
        for i, (name, job, ai) in FILE_AGENTS.items():
            agents.append({"id": i, "name": name, "job": job, "tools": "the files you choose", "ai": ai, "group": "files"})
        for i, (name, focus) in people.items():
            agents.append({"id": i, "name": name, "job": f"Specialist in {focus}", "tools": "shared knowledge", "ai": True,
                           "group": "team"})
        for a in agents:
            now, u = store.active(a["id"]), used.get(a["id"], {})
            a |= {"version": now["version"], "extra": now["extra"], "model": (now["model"] or default) if a["ai"] else "",
                  "calls": u.get("calls", 0), "failed": u.get("failed", 0), "seconds": u.get("seconds") or 0,
                  "tokens": u.get("tokens") or 0, "last": u.get("last"), "improvable": a["id"] in IMPROVABLE,
                  "waiting": a["id"] in waiting, "paused": a["id"] in paused,
                  "access": "Uses " + a["tools"] if a["group"] == "search" else "Can read " + a["tools"] if a["tools"] != "none" else "Reads the question only"}
        backup = store.path.with_name("system-backup.db")
        linked = providers.connected()
        return {"agents": agents, "task": self.task, "default": default, "health": self.health(),
                "providers": [{"id": i, "name": n, "key": k, "connected": i in linked, "main": i == providers.main_provider()}
                              for i, (n, _, k) in providers.PROVIDERS.items()],
                "backup_model": store.setting("backup_model", ""),
                "busy": self.job["state"] == "running" or self.task["state"] == "running",
                "google": store.setting("google_search", "") == "on",
                "watches": store.rows("select id, source, query, hours, last from watches order by id"),
                "searches": store.rows("select * from searches order by id desc limit 15"),
                "messages": store.rows("select * from messages order by id desc limit 60"),
                "knowledge": store.rows("select id, claim, quote, document, disputed, last_seen, url, expires from knowledge "
                                        "order by last_seen desc limit 40"),
                "facts": store.rows("select count(*) n from knowledge")[0]["n"],
                "proposals": store.rows("select * from proposals order by id desc limit 20"),
                "versions": store.rows("select * from versions order by id desc limit 20"),
                "models": store.rows("select * from models order by fresh desc, id"),
                "events": store.rows("select * from events order by id desc limit 40"),
                "checked": float(store.setting("models_checked", "0")), "hours": float(store.setting("model_hours", "6")),
                "backup": backup.stat().st_mtime if backup.is_file() else 0}

    def file_action(self, file: str, action: str, data: dict) -> dict:
        files = self.files
        if action == "rename":
            files.rename(file, data.get("name"))
        elif action == "delete":
            files.delete(file)
        elif action == "retry":
            files.retry(file)
        elif action == "read-picture":
            files.read_picture(file, self.llm())
        elif action == "clean-table":
            return outputs.export_table(files, file, data.get("table"), data.get("format"))
        else:
            raise ValueError("Unknown action.")
        return {"ok": True}

    def by_meaning(self, on) -> dict:
        if type(on) is not bool:
            raise ValueError("Choose on or off.")
        if on and not (self.files.key or self.files.embed_with):
            raise ValueError("Search by meaning needs a Gemini key.")
        self.files.run("insert or replace into settings values('meaning', ?)", "on" if on else "")
        if on:
            self.files.pool.submit(self.files.embed_missing)
        else:
            self.files.run("update chunks set vector=null")
        return {"ok": True}

    def admin(self, action: str, data: dict) -> dict:
        store, agent = self.store, data.get("agent")
        if action == "add":
            add_specialist(store, data.get("name"), data.get("focus"))
        elif action == "improve":
            llm = self.make_llm()
            self.work("Testing the agent and one new instruction. This takes about a minute.",
                      lambda: improve.improve(agent, llm, store))
        elif action == "test-model":
            llm = self.make_llm()
            self.work("Testing the model on the fixed case. This takes about a minute.",
                      lambda: improve.test_model(agent, data.get("model"), llm, store))
        elif action == "check-models":
            llm = self.make_llm()

            def check():
                new = improve.check_models(llm, store)
                return {"text": f"New models: {', '.join(new)}." if new else "The list is up to date."}
            self.work("Reading the provider's model list.", check)
        elif action in ("approve", "decline"):
            if type(data.get("id")) is not int:
                raise ValueError("That change was not found.")
            improve.decide(store, data["id"], action == "approve")
        elif action == "roll-back":
            if agent not in REPORT_AGENTS and agent not in specialists(store):
                raise ValueError("That agent was not found.")
            store.event(f"{improve.name_of(store, agent)}: you went back to version {store.roll_back(agent)}.", "AGENT_UPDATED")
        elif action in ("pause", "resume"):
            set_paused(store, agent, action == "pause")
        elif action == "ai":
            found = next((c for c in providers.choices() if c["id"] == data.get("model")), None)
            if not found:
                raise ValueError("Choose an AI from the list.")
            if found["missing"]:
                raise ValueError(f"{found['label']} is not connected yet. Save your key under the name {found['missing']}, then start the app again.")
            store.set("ai_model", found["id"])
            store.event(f"You chose {found['label']}.", "MODEL_UPDATED")
        elif action == "connect":   # the key is never logged or sent back to the page
            title, address, name = providers.PROVIDERS["anthropic"]
            key = data.get("key")
            if not isinstance(key, str) or not re.fullmatch(r"[\w-]{20,300}", key := key.strip(), re.ASCII):
                raise ValueError("That does not look like a key. Copy the whole key from the Claude Console.")
            try:
                ClaudeLLM(address, "any", key).list_models()   # free
            except LLMError as exc:
                if re.search(r"HTTP Error 40[13]", str(exc)):
                    raise ValueError("Claude did not accept this key. Copy the whole key again, or make a new one.") from None
                raise ValueError("Claude could not be reached, so the key was not saved. Try again in a moment.") from None
            save_key(name, key)
            store.event(f"You connected {title}.", "MODEL_UPDATED")
        elif action == "disconnect":
            title, _, name = providers.PROVIDERS["anthropic"]
            save_key(name, "")
            if store.setting("ai_model", "").startswith("anthropic:"):
                store.set("ai_model", "")
            store.event(f"You removed the key of {title}.", "MODEL_UPDATED")
        elif action == "backup-model":
            model = data.get("model")
            if model != "" and not store.rows("select id from models where id=?", str(model)):
                raise ValueError("Choose a model from the list. Check for new models first.")
            store.set("backup_model", model)
            store.event(f"Backup model: {model or 'none'}.", "MODEL_UPDATED")
        elif action == "schedule":
            if data.get("hours") not in (0, 6, 24, 168):
                raise ValueError("Choose one of the listed times.")
            store.set("model_hours", str(data["hours"]))
        elif action == "google":
            if type(data.get("on")) is not bool:
                raise ValueError("Choose on or off.")
            store.set("google_search", "on" if data["on"] else "")
            store.event(f"Google Search is {'on' if data['on'] else 'off'}.")
        elif action == "watch":
            search.watch(store, data.get("source"), data.get("query"), data.get("hours"))
        elif action == "unwatch":
            if type(data.get("id")) is not int:
                raise ValueError("That topic was not found.")
            store.run("delete from watches where id=?", data["id"])
        elif action == "forget":
            if type(data.get("id")) is int:
                store.run("delete from knowledge where id=?", data["id"])
            elif data.get("all") is True:
                store.run("delete from knowledge")
                store.event("You cleared the shared knowledge.")
            else:
                raise ValueError("Choose what to remove.")
        else:
            raise ValueError("Unknown action.")
        return {"ok": True}


def make_server(app: App, port: int) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, body, code=200, kind="application/json", csp=CSP):
            body = body if isinstance(body, str) else json.dumps(body)
            raw = body.encode("utf-8", "replace")
            self.send_response(code)
            for name, value in (("Content-Type", f"{kind}; charset=utf-8"), ("Content-Length", str(len(raw))),
                                ("Content-Security-Policy", csp), ("X-Content-Type-Options", "nosniff"),
                                ("Referrer-Policy", "no-referrer"), ("Cache-Control", "no-store")):
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(raw)

        def stream(self):
            """Live events (Server-Sent Events). A page that reconnects gets what it missed."""
            if not app.listeners.acquire(blocking=False):
                return self.reply({"error": "Too many live pages are open."}, 503)
            try:
                last = self.headers.get("Last-Event-ID", "")
                last = int(last) if last.isdecimal() else app.store.last_event()
                self.send_response(200)
                for name, value in (("Content-Type", "text/event-stream"), ("Cache-Control", "no-store"),
                                    ("X-Content-Type-Options", "nosniff")):
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(f"id: {last}\ndata: {{}}\n\n".encode())
                while True:
                    self.wfile.flush()
                    news = app.store.events_after(last, wait=15)
                    for event in news:
                        last = event["id"]
                        self.wfile.write(f"id: {last}\ndata: {json.dumps(event)}\n\n".encode())
                    if not news:
                        self.wfile.write(b": still here\n\n")   # also shows whether the page is gone
            except OSError:
                pass   # the page was closed
            finally:
                app.listeners.release()

        def download(self, data: bytes, name: str, kind: str):
            self.send_response(200)
            for key, value in (("Content-Type", kind), ("Content-Length", str(len(data))), ("X-Content-Type-Options", "nosniff"), ("Cache-Control", "no-store"),
                               ("Content-Security-Policy", "sandbox"), ("Content-Disposition", f"attachment; filename*=UTF-8''{quote(name)}")):
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(data)

        def upload(self):
            """One file as raw bytes. The special header cannot be sent by another website without permission."""
            self.close_connection = True   # an unread rest must not be taken for the next request
            try:
                size, name = int(self.headers.get("Content-Length", "")), unquote(self.headers["X-File-Name"])
                if size > MAX_FILE:
                    return self.reply({"error": f"This file is too large. The limit is {MAX_FILE // 1_000_000} MB."}, 413)
                self.connection.settimeout(60)
                return self.reply(app.files.receive(self.rfile, size, name), 202)
            except (ValueError, OSError) as exc:
                return self.reply({"error": str(exc) if isinstance(exc, ValueError) else "The upload stopped before the end. Please add the file again."}, 400)

        def is_local(self) -> bool:
            """Refuse other websites that try to reach the app through the browser."""
            here = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
            origin = self.headers.get("Origin")
            return self.headers.get("Host") in here and (origin is None or origin.removeprefix("http://") in here)

        def do_GET(self):
            if not self.is_local():
                return self.reply({"error": "Not allowed."}, 403)
            if file := {"/": PAGE, "/system": SYSTEM_PAGE, "/files": FILES_PAGE, "/projects": PROJECTS_PAGE}.get(self.path):   # all pages share the look and the menu of the first one
                first, page = PAGE.read_text(encoding="utf-8"), file.read_text(encoding="utf-8")
                for mark, part in (("<!--style-->", r"<style>.*?</style>"), ("<!--ai-code-->", r"<script>/\*ai.*?</script>"), ("<!--side-->", r'<nav id="side".*?</nav>')):
                    page = page.replace(mark, re.search(part, first, re.DOTALL)[0])
                page = re.sub(r"<!--file-only.*?<!--/file-only-->\n", "", page, flags=re.DOTALL)
                return self.reply(page.replace(f'<a href="{self.path}">', f'<a href="{self.path}" aria-current="page">', 1), kind="text/html", csp=PAGE_CSP)
            if self.path.startswith("/api/"):
                try:
                    if self.path == "/api/files":
                        return self.reply(app.files.overview() | {"ready": app.ready()})
                    if m := re.fullmatch(r"/api/files/(\w+)(?:\?from=(\d{1,7}))?", self.path):
                        return self.reply(app.files.detail(m[1], int(m[2] or 1)))
                    if self.path == "/api/projects":
                        return self.reply(projects.overview(app.files, app.saved()))
                    if m := re.fullmatch(r"/api/answers/(\w+)", self.path):
                        return self.reply(app.files.saved(m[1]))
                    if m := re.fullmatch(r"/api/exports/(\w+)", self.path):
                        return self.download(*outputs.fetch(app.files, m[1]))
                except ValueError as exc:
                    return self.reply({"error": str(exc)}, 404)
            if self.path.startswith("/here.svg"):   # lets a page opened as a file find the running app
                return self.reply('<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"/>', kind="image/svg+xml")
            if self.path == "/events":
                return self.stream()
            if self.path == "/health":
                health = app.health()
                return self.reply(health, 200 if health["ok"] else 503)
            if self.path == "/system/data":
                return self.reply(app.system())
            if self.path == "/status":
                job = app.job
                self.reply({**job, "ready": app.ready(), "example": "example" in app.reports,
                            "ai": {"now": app.store.setting("ai_model", ""), "choices": providers.choices()}})
                return job["state"] == "done" and job.pop("google", None)   # shown once, never kept
            if self.path == "/roles":
                return self.reply({"roles": [{"id": i, "label": r["label"], "questions": r["questions"]}
                                             for i, r in ROLES.items()]})
            found = re.fullmatch(r"/report/([\w-]+)", self.path)
            html = app.report(found[1]) if found else None
            if html:
                return self.reply(html, kind="text/html")
            if self.path == "/saved":
                return self.reply({"reports": app.saved()})
            return self.reply({"error": "Not found."}, 404)

        def do_DELETE(self):
            m = re.fullmatch(r"/api/files/(\w+)", self.path)
            if not self.is_local() or not m:
                return self.reply({"error": "Not allowed."}, 403)
            try:
                app.files.delete(m[1])
            except (ValueError, OSError) as exc:
                return self.reply({"error": str(exc) if isinstance(exc, ValueError) else "The file is in use. Try again in a moment."}, 400)
            return self.reply({"ok": True})

        def do_POST(self):
            if self.path == "/api/files/upload" and self.is_local() and self.headers.get("X-File-Name"):
                return self.upload()
            if not self.is_local() or self.headers.get("Content-Type") != "application/json":
                self.close_connection = True
                return self.reply({"error": "Not allowed."}, 403)
            try:
                size = int(self.headers.get("Content-Length", ""))
            except ValueError:
                size = -1
            if not 0 <= size <= MAX_BODY:
                self.close_connection = True
                return self.reply({"error": "The documents are too large. Use at most 15 MB in total."}, 413)
            body = self.rfile.read(size)
            try:
                if self.path == "/demo":
                    started = app.start(demo.QUESTION, demo.SOURCES, demo.ScriptedLLM(), demo.NOTICE)
                elif self.path == "/fetch":
                    data = json.loads(body)
                    if not isinstance(data, dict) or not isinstance(data.get("url"), str):
                        raise ValueError("Please type a web link.")
                    name, text = fetch(data["url"])
                    return self.reply({"name": name, "text": text})
                elif self.path.startswith("/api/"):
                    data = json.loads(body)
                    if not isinstance(data, dict):
                        raise ValueError("Unknown action.")
                    if self.path == "/api/query":
                        llm = app.llm()
                        return self.reply(app.files.ask(data.get("question"), data.get("files"), data.get("mode", "ask"), Metered(llm, app.store, "files")))
                    if self.path == "/api/exports":
                        return self.reply(outputs.export_answer(app.files, str(data.get("answer")), data.get("format")))
                    if self.path == "/api/projects/find":
                        return self.reply(projects.find(app.files, data.get("words"), app.saved()))
                    if self.path.startswith("/api/projects/"):
                        return self.reply(projects.act(app.files, self.path.removeprefix("/api/projects/"), data, app.saved()))
                    if self.path == "/api/meaning":
                        return self.reply(app.by_meaning(data.get("on")))
                    if m := re.fullmatch(r"/api/files/(\w+)/([\w-]+)", self.path):
                        return self.reply(app.file_action(m[1], m[2], data))
                    return self.reply({"error": "Not found."}, 404)
                elif self.path.startswith("/system/"):
                    data = json.loads(body)
                    if not isinstance(data, dict):
                        raise ValueError("Unknown action.")
                    return self.reply(app.admin(self.path.removeprefix("/system/"), data))
                elif self.path == "/team":
                    llm = app.quick_llm()
                    llm.timeout = 30
                    run = f"{time.strftime('team-%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}"
                    return self.reply(ask_team(read_question(json.loads(body)), Metered(llm, app.store, run), app.store, run))
                elif self.path == "/topic":
                    data = json.loads(body)
                    if not isinstance(data, dict) or not isinstance(data.get("topic"), str):
                        raise ValueError("Please type a topic.")
                    name, text, shortened = look_up(data["topic"])
                    return self.reply({"name": name, "text": text, "shortened": shortened})
                elif self.path == "/search":
                    data = json.loads(body)
                    started = app.start_search(read_question(data), check_role(data.get("role")))
                elif self.path == "/quick":
                    data = json.loads(body)
                    question, detailed = read_question(data), data.get("detailed") is True
                    llm = app.quick_llm()
                    llm.timeout = 30 if detailed else llm.timeout
                    return self.reply({"answer": quick_answer(question, Metered(llm, app.store, "quick"), detailed)})
                elif self.path == "/followup":
                    data = json.loads(body)
                    question = read_question(data)
                    return self.reply(app.follow_up(str(data.get("report")), question, check_role(data.get("role"))))
                elif self.path == "/research":
                    data = json.loads(body)
                    question, documents = read_request(data)
                    started = app.start(question, documents, app.llm(), role=check_role(data.get("role")))
                else:
                    return self.reply({"error": "Not found."}, 404)
            except (ValueError, LLMError) as exc:
                return self.reply({"error": str(exc)}, 400)
            except (OSError, sqlite3.Error) as exc:
                print(f"Unexpected error: {exc!r}", file=sys.stderr)
                return self.reply({"error": "Something went wrong. Details are in the black window."}, 500)
            if not started:
                return self.reply({"error": "A report is already being made. Please wait."}, 409)
            return self.reply({"ok": True}, 202)

    class Server(ThreadingHTTPServer):
        allow_reuse_address = os.name != "nt"   # on Windows, reuse would let two apps share one port

    return Server(("127.0.0.1", port), Handler)


def serve(port: int, out: Path, open_browser: bool = True) -> None:
    load_key()
    try:
        app = App(out)
        server = make_server(app, port)
    except OSError as exc:
        raise OSError(f"Port {port} is busy. The app may already be open. Otherwise add: --port {port + 1}") from exc
    url = f"http://127.0.0.1:{port}"
    print(f"The app is open at {url}\nKeep this window open. Press Ctrl+C to stop.", flush=True)
    app.store.backup()
    app.files.recover()
    Broker(app.store).recover()
    improve.start_scheduler(app.store, app.make_llm)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
