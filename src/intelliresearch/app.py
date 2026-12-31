"""A small local web app. It listens only on this computer and keeps the API key out of the page."""
from __future__ import annotations

import base64
import json
import os
import re
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import demo
from .board import Board
from .llm import ChatLLM, LLMError
from .report import CSS, render
from .roles import ROLES, check_role
from .sources import fetch, html_text, look_up, pdf_text
from .swarm import quick_answer, research, write

PAGE = Path(__file__).with_name("app.html")
EXAMPLE = Path(__file__).parents[2] / "examples/python-upgrade/report.html"
TYPES = {".txt", ".md", ".html", ".htm", ".pdf"}
MAX_BODY, MAX_FILES, MAX_QUESTION = 20_000_000, 20, 1000
CSP = "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'self'; base-uri 'none'; form-action 'none'"
PAGE_CSP = CSP + "; script-src 'unsafe-inline'; connect-src 'self'; frame-src 'self'"


def load_key() -> None:
    """On Windows, find a saved key even if this window was opened before the key was saved."""
    if os.name != "nt" or os.environ.get("GEMINI_API_KEY") or os.environ.get("IR_BASE_URL"):
        return
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            os.environ["GEMINI_API_KEY"] = str(winreg.QueryValueEx(key, "GEMINI_API_KEY")[0]).strip()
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


class App:
    """One research job at a time, so a free model key is not overloaded."""

    def __init__(self, out: Path, make_llm=ChatLLM.from_env):
        self.out, self.make_llm = out, make_llm
        self.lock = threading.Lock()
        self.job: dict = {"state": "idle"}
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

    def quick_llm(self):
        """Short questions normally take a second or two, so retry a request that hangs instead of waiting a minute."""
        llm = self.make_llm()
        llm.timeout = 15
        return llm

    def follow_up(self, name: str, question: str, role: str = "") -> dict:
        """Answer from the checked claims of one report. The output gate checks each sentence again."""
        folder = EXAMPLE.parent if name == "example" else self.out / name
        file = folder / "blackboard.json"
        if not re.fullmatch(r"[\w-]+", name) or not file.is_file():
            raise ValueError("That report was not found.")
        result = write(Board.load_checked(file, question), self.quick_llm(), role=role)
        return {"sentences": [s for section in result.sections for s in section["sentences"]],
                "removed": len(result.dropped)}

    def ready(self) -> bool:
        try:
            self.make_llm()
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
            result = research(question, documents, llm, on_step=lambda s: self.job.update(step=s), role=role)
            name = time.strftime("app-%Y%m%d-%H%M%S")
            html = render(result, notice)
            folder = self.out / name
            result.board.save(folder / "blackboard.json")
            (folder / "report.html").write_text(html, encoding="utf-8")
            board = result.board
            self.job = {"state": "done", "report": name, "passed": len(board.admitted()),
                        "rejected": len(board.rejected()),
                        "second": sum(bool(e.repairs) for e in board.admitted()), "removed": len(result.dropped),
                        "unread": len(board.gaps()), "folder": str(folder.resolve())}
        except (LLMError, ValueError, OSError) as exc:
            self.job = {"state": "failed", "error": str(exc)}
        except Exception as exc:   # the page must never wait forever
            print(f"Unexpected error: {exc!r}", file=sys.stderr)
            self.job = {"state": "failed", "error": "Something went wrong. Details are in the black window."}


def make_server(app: App, port: int) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, body, code=200, kind="application/json", csp=CSP):
            body = body if isinstance(body, str) else json.dumps(body)
            raw = body.encode("utf-8")
            self.send_response(code)
            for name, value in (("Content-Type", f"{kind}; charset=utf-8"), ("Content-Length", str(len(raw))),
                                ("Content-Security-Policy", csp), ("X-Content-Type-Options", "nosniff"),
                                ("Referrer-Policy", "no-referrer"), ("Cache-Control", "no-store")):
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(raw)

        def is_local(self) -> bool:
            """Refuse other websites that try to reach the app through the browser."""
            here = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
            origin = self.headers.get("Origin")
            return self.headers.get("Host") in here and (origin is None or origin.removeprefix("http://") in here)

        def do_GET(self):
            if not self.is_local():
                return self.reply({"error": "Not allowed."}, 403)
            if self.path == "/":
                return self.reply(PAGE.read_text(encoding="utf-8"), kind="text/html", csp=PAGE_CSP)
            if self.path == "/status":
                return self.reply({**app.job, "ready": app.ready(), "example": "example" in app.reports})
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

        def do_POST(self):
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
                elif self.path == "/topic":
                    data = json.loads(body)
                    if not isinstance(data, dict) or not isinstance(data.get("topic"), str):
                        raise ValueError("Please type a topic.")
                    name, text, shortened = look_up(data["topic"])
                    return self.reply({"name": name, "text": text, "shortened": shortened})
                elif self.path == "/quick":
                    data = json.loads(body)
                    question, detailed = read_question(data), data.get("detailed") is True
                    llm = app.quick_llm()
                    llm.timeout = 30 if detailed else llm.timeout
                    return self.reply({"answer": quick_answer(question, llm, detailed)})
                elif self.path == "/followup":
                    data = json.loads(body)
                    question = read_question(data)
                    return self.reply(app.follow_up(str(data.get("report")), question, check_role(data.get("role"))))
                elif self.path == "/research":
                    data = json.loads(body)
                    question, documents = read_request(data)
                    started = app.start(question, documents, app.make_llm(), role=check_role(data.get("role")))
                else:
                    return self.reply({"error": "Not found."}, 404)
            except (ValueError, LLMError) as exc:
                return self.reply({"error": str(exc)}, 400)
            if not started:
                return self.reply({"error": "A report is already being made. Please wait."}, 409)
            return self.reply({"ok": True}, 202)

    class Server(ThreadingHTTPServer):
        allow_reuse_address = os.name != "nt"   # on Windows, reuse would let two apps share one port

    return Server(("127.0.0.1", port), Handler)


def serve(port: int, out: Path, open_browser: bool = True) -> None:
    load_key()
    try:
        server = make_server(App(out), port)
    except OSError as exc:
        raise OSError(f"Port {port} is busy. The app may already be open. Otherwise add: --port {port + 1}") from exc
    url = f"http://127.0.0.1:{port}"
    print(f"The app is open at {url}\nKeep this window open. Press Ctrl+C to stop.", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
