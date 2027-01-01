"""Projects: one place for the files, answers, reports, notes and tasks of one piece of work.

They live in the files' database, so a deleted file also leaves every project. No AI is used here.
"""
from __future__ import annotations

import datetime
import json
import secrets
import time

from .files import Files

MOST, MOST_ENTRIES = 100, 300
KINDS = ("file", "answer", "report")


def _text(value, most: int, what: str, empty: bool = False) -> str:
    text = value.strip() if isinstance(value, str) else ""
    if not text and not empty:
        raise ValueError(f"Please type {what}.")
    if len(text) > most:
        raise ValueError(f"Please use at most {most:,} characters.")
    return text


def overview(files: Files, reports: list[dict]) -> dict:
    """Everything the page shows. reports = the saved reports of the app."""
    known = {"file": {f["id"]: f["name"] for f in files.rows("select id, name from files order by name collate nocase")},
             "answer": {a["id"]: json.loads(a["answer"])["question"] for a in files.rows("select id, answer from answers order by at desc")},
             "report": {r["id"]: r["question"] for r in reports}}
    projects = files.rows("select * from projects order by at desc")
    links, entries = files.rows("select * from links order by at"), files.rows("select * from entries order by done, due='', due, id desc")
    for p in projects:
        p["links"] = [{"kind": k["kind"], "id": k["ref"], "name": known[k["kind"]][k["ref"]]} for k in links if k["project"] == p["id"] and k["ref"] in known[k["kind"]]]
        p["entries"] = [{k: e[k] for k in ("id", "kind", "text", "due", "done", "at")} for e in entries if e["project"] == p["id"]]
    return {"projects": projects, "known": {k: [{"id": i, "name": n} for i, n in v.items()] for k, v in known.items()}}


def act(files: Files, action: str, data: dict, reports: list[dict]) -> dict:
    now, project, entry = time.time(), data.get("project"), data.get("id")
    if action == "new":
        if files.rows("select count(*) n from projects")[0]["n"] >= MOST:
            raise ValueError(f"You can have {MOST} projects at most. Delete one first.")
        project = secrets.token_hex(6)
        files.run("insert into projects values(?,?,?,?)", project, _text(data.get("name"), 80, "a name"), "", now)
        return {"ok": True, "id": project}
    if not isinstance(project, str) or not files.rows("select 1 from projects where id=?", project):
        raise ValueError("That project was not found.")
    if action == "change":
        files.run("update projects set name=?, about=? where id=?", _text(data.get("name"), 80, "a name"), _text(data.get("about"), 500, "", True), project)
    elif action == "delete":   # files, answers and reports stay
        with files.db() as con:
            for table, key in (("links", "project"), ("entries", "project"), ("projects", "id")):
                con.execute(f"delete from {table} where {key}=?", (project,))
    elif action in ("link", "unlink"):
        kind, ref = data.get("kind"), data.get("ref")
        if kind not in KINDS or not isinstance(ref, str):
            raise ValueError("Choose something from the list.")
        if action == "unlink":
            files.run("delete from links where project=? and kind=? and ref=?", project, kind, ref)
        else:
            if not (any(r["id"] == ref for r in reports) if kind == "report" else files.rows(f"select 1 from {kind}s where id=?", ref)):
                raise ValueError("That was not found. It may have been deleted.")
            files.run("insert or ignore into links values(?,?,?,?)", project, kind, ref, now)
    elif action == "add":
        kind, due = data.get("kind"), data.get("due") or ""
        if kind not in ("note", "task"):
            raise ValueError("Choose a note or a task.")
        if due:
            try:
                due = datetime.date.fromisoformat(due).isoformat()
            except (TypeError, ValueError):
                raise ValueError("Please choose a correct date.") from None
        if files.rows("select count(*) n from entries where project=?", project)[0]["n"] >= MOST_ENTRIES:
            raise ValueError("This project is full. Delete old notes or tasks first.")
        files.run("insert into entries(project, kind, text, due, done, at) values(?,?,?,?,0,?)", project, kind,
                  _text(data.get("text"), 5000 if kind == "note" else 300, f"the {kind}"), due if kind == "task" else "", now)
    elif action in ("done", "remove"):
        if type(entry) is not int or not files.rows("select 1 from entries where id=? and project=?", entry, project):
            raise ValueError("That was not found.")
        if action == "remove":
            files.run("delete from entries where id=?", entry)
        else:
            files.run("update entries set done=? where id=? and kind='task'", 1 if data.get("done") is True else 0, entry)
    else:
        raise ValueError("Unknown action.")
    return {"ok": True}


def find(files: Files, words, reports: list[dict]) -> dict:
    """Every project, note, task, file, answer and report that holds all the words."""
    words = _text(words, 200, "what you look for").casefold().split()
    seen = overview(files, reports)
    found = []
    for p in seen["projects"]:
        found.append({"kind": "project", "id": p["id"], "name": p["name"], "text": f"{p['name']} {p['about']}"})
        found += [{"kind": e["kind"], "id": p["id"], "name": e["text"][:200], "text": e["text"], "in": p["name"]} for e in p["entries"]]
    for kind in KINDS:
        found += [{"kind": kind, **k, "text": k["name"]} for k in seen["known"][kind]]
    hits = [f for f in found if all(w in f["text"].casefold() for w in words)]
    return {"found": [{k: v for k, v in f.items() if k != "text"} for f in hits[:60]], "total": len(hits)}
