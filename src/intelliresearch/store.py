"""What the agents remember between runs: calls, messages, shared knowledge, versions and an activity log. One SQLite file."""
from __future__ import annotations

import shutil
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from .verify import tokens

SCHEMA = """
create table if not exists calls(id integer primary key, run text, agent text, model text, version int, at real, seconds real,
  tokens int, error text);
create table if not exists messages(id integer primary key, run text, sender text, receiver text, kind text, text text, at real);
create table if not exists problems(id integer primary key, run text, agent text, text text, at real);
create table if not exists knowledge(id integer primary key, claim text, quote text, document text, run text, disputed int,
  first_seen real, last_seen real, unique(claim, document));
create table if not exists versions(id integer primary key, agent text, version int, extra text, model text, note text, at real,
  active int);
create table if not exists proposals(id integer primary key, agent text, kind text, value text, old_score int, new_score int,
  best int, detail text, state text, at real);
create table if not exists specialists(id text primary key, name text, focus text);
create table if not exists models(id text primary key, first_seen real, fresh int);
create table if not exists events(id integer primary key, text text, at real);
create table if not exists settings(name text primary key, value text);
"""

# Each step runs once per file, in order. Never change a step that was published; add a new one.
MIGRATIONS = ["""
alter table messages add column priority int default 5;
alter table messages add column status text default 'done';
alter table messages add column attempts int default 0;
alter table messages add column error text default '';
alter table messages add column key text;
create unique index message_key on messages(key);
create index message_run on messages(run);
create index call_agent on calls(agent, version);
alter table events add column type text default 'INFO';
create table paused(agent text primary key);
""", """
alter table knowledge add column url text default '';
alter table knowledge add column published text default '';
alter table knowledge add column expires real default 0;
create table searches(id integer primary key, run text, question text, kind text, queries text, sources text, passed int, at real);
create table watches(id integer primary key, source text, query text, hours int, last real default 0, seen text);
"""]


class Store:
    def __init__(self, path: Path):
        self.path = path
        self.ready = False
        self.lock = threading.Lock()
        self.news = threading.Condition()   # wakes live pages when an event is saved

    def _prepare(self) -> None:
        """Create the file, or bring an older one up to date after keeping a copy of it."""
        with self.lock:
            if self.ready:
                return
            self.path.parent.mkdir(parents=True, exist_ok=True)
            old = self.path.is_file()
            con = sqlite3.connect(self.path, timeout=10)
            try:
                done = con.execute("pragma user_version").fetchone()[0]
                if done > len(MIGRATIONS):
                    raise ValueError("The agents' file was made by a newer version of this app. Please update the app.")
                if old and done < len(MIGRATIONS):
                    shutil.copyfile(self.path, self.path.with_name(f"system-before-{len(MIGRATIONS)}.db"))
                con.executescript(SCHEMA)
                for number, step in enumerate(MIGRATIONS[done:], done + 1):
                    con.executescript(f"begin;{step}pragma user_version={number};commit;")
            finally:
                con.close()
            self.ready = True

    @contextmanager
    def db(self):
        """A short connection per use, so many threads can share the file and it is never left locked."""
        if not self.ready:
            self._prepare()
        con = sqlite3.connect(self.path, timeout=10)
        con.row_factory = sqlite3.Row
        try:
            with con:
                yield con
        finally:
            con.close()

    def rows(self, sql: str, *args) -> list[dict]:
        with self.db() as con:
            return [dict(r) for r in con.execute(sql, args)]

    def run(self, sql: str, *args) -> int:
        with self.db() as con:
            return con.execute(sql, args).lastrowid or 0

    def backup(self) -> None:
        """Keep yesterday's file next to today's."""
        if self.path.is_file():
            with self.db() as con:
                copy = sqlite3.connect(self.path.with_name("system-backup.db"))
                try:
                    con.backup(copy)
                finally:
                    copy.close()

    # Activity
    def event(self, text: str, type: str = "INFO") -> None:
        """Save one event and wake everyone who listens."""
        self.run("insert into events(text, at, type) values(?,?,?)", text, time.time(), type)
        with self.news:
            self.news.notify_all()

    def events_after(self, last: int, wait: float = 0) -> list[dict]:
        """Events newer than an id, so a listener that was away can catch up. Waits for one if there are none."""
        sql = "select id, type, text, at from events where id>? order by id limit 100"
        with self.news:
            found = self.rows(sql, last)
            if not found and wait:
                self.news.wait(wait)
                found = self.rows(sql, last)
            return found

    def last_event(self) -> int:
        return self.rows("select coalesce(max(id), 0) n from events")[0]["n"]

    def paused(self) -> set[str]:
        return {r["agent"] for r in self.rows("select agent from paused")}

    def message(self, run: str, sender: str, receiver: str, kind: str, text: str) -> None:
        self.run("insert into messages(run, sender, receiver, kind, text, at) values(?,?,?,?,?,?)",
                 run, sender, receiver, kind, text[:2000], time.time())

    def problem(self, run: str, agent: str, text: str) -> None:
        self.run("insert into problems(run, agent, text, at) values(?,?,?,?)", run, agent, text[:300], time.time())

    def call(self, run, agent, model, version, seconds, tokens_used, error) -> None:
        self.run("insert into calls(run, agent, model, version, at, seconds, tokens, error) values(?,?,?,?,?,?,?,?)",
                 run, agent, model, version, time.time(), seconds, tokens_used, error)

    # Versions. Version 1 is the instructions in the code; later ones add text or change the model.
    def active(self, agent: str) -> dict:
        found = self.rows("select * from versions where agent=? and active=1", agent)
        return found[0] if found else {"version": 1, "extra": "", "model": "", "note": "First version", "at": 0}

    def new_version(self, agent: str, extra: str, model: str, note: str) -> int:
        with self.db() as con:
            last = con.execute("select max(version) from versions where agent=?", (agent,)).fetchone()[0] or 1
            con.execute("update versions set active=0 where agent=?", (agent,))
            con.execute("insert into versions(agent, version, extra, model, note, at, active) values(?,?,?,?,?,?,1)",
                        (agent, last + 1, extra, model, note, time.time()))
        return last + 1

    def roll_back(self, agent: str) -> int:
        """Go back one version. Returns the version now in use."""
        with self.db() as con:
            now = con.execute("select version from versions where agent=? and active=1", (agent,)).fetchone()
            if not now:
                raise ValueError("This agent already uses its first version.")
            before = con.execute("select max(version) from versions where agent=? and version<?", (agent, now[0])).fetchone()[0]
            con.execute("update versions set active=0 where agent=?", (agent,))
            if before:
                con.execute("update versions set active=1 where agent=? and version=?", (agent, before))
        return before or 1

    # Shared knowledge: only claims that passed every check, with their quote and source.
    def learn(self, claim: str, quote: str, document: str, run: str, disputed: bool, url: str = "",
              published: str = "", expires: float = 0) -> None:
        now = time.time()
        self.run("insert into knowledge(claim, quote, document, run, disputed, first_seen, last_seen, url, published, expires) "
                 "values(?,?,?,?,?,?,?,?,?,?) "
                 "on conflict(claim, document) do update set last_seen=excluded.last_seen, quote=excluded.quote, "
                 "disputed=excluded.disputed, expires=excluded.expires", claim, quote, document, run, int(disputed), now, now,
                 url, published, expires)

    def recall(self, question: str, limit: int = 8) -> list[dict]:
        """Facts that share at least two longer words with the question, best match first. Old web facts are left out."""
        wanted = {t for t in tokens(question) if len(t) > 3}
        scored = [(len(wanted & set(tokens(f"{r['claim']} {r['document']}"))), r)
                  for r in self.rows("select * from knowledge where expires=0 or expires>? order by last_seen desc limit 5000", time.time())]
        return [r for score, r in sorted(scored, key=lambda s: -s[0]) if score >= 2][:limit]

    def setting(self, name: str, default: str) -> str:
        found = self.rows("select value from settings where name=?", name)
        return found[0]["value"] if found else default

    def set(self, name: str, value: str) -> None:
        self.run("insert into settings values(?,?) on conflict(name) do update set value=excluded.value", name, value)
