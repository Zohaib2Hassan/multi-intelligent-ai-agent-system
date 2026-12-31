"""Reliable delivery of work between agents. The queue is the messages table, so nothing is lost if the app closes.

queued -> working -> done, or back to queued for another try, or dead after the last try.
"""
from __future__ import annotations

import re
import time
from concurrent.futures import ThreadPoolExecutor

from .llm import LLMError
from .store import Store

TYPES = {"task", "review", "result", "rejected", "objection", "failed"}
TRIES = 2
# The model client has already repeated these. Trying again at once would only use up the limit.
_NO_RETRY = re.compile(r"HTTP \d{3}|Could not reach")


class Broker:
    def __init__(self, store: Store):
        self.store = store

    def send(self, task: str, sender: str, receiver: str, kind: str, text: str, key: str, priority: int = 5) -> int:
        """Queue one message. The same key is never queued twice; the first message's id is returned instead."""
        if kind not in TYPES or not all(isinstance(v, str) and v for v in (task, sender, receiver, text, key)):
            raise ValueError("A message needs a known type, a task, a sender, a receiver, a text and a key.")
        if not 1 <= priority <= 9:
            raise ValueError("Priority goes from 1 (first) to 9 (last).")
        with self.store.db() as con:
            con.execute("insert or ignore into messages(run, sender, receiver, kind, text, at, priority, status, key) "
                        "values(?,?,?,?,?,?,?,'queued',?)", (task, sender, receiver, kind, text, time.time(), priority, key))
            return con.execute("select id from messages where key=?", (key,)).fetchone()[0]

    def _claim(self, message: int) -> dict | None:
        """Take one queued message. Only one worker can win."""
        with self.store.db() as con:
            if not con.execute("update messages set status='working', attempts=attempts+1 where id=? and status='queued'",
                               (message,)).rowcount:
                return None
            return dict(con.execute("select * from messages where id=?", (message,)).fetchone())

    def _finish(self, message: int, status: str, error: str = "") -> None:
        self.store.run("update messages set status=?, error=? where id=?", status, error[:300], message)

    def _work(self, message: int, handler):
        while m := self._claim(message):
            try:
                reply = handler(m)
            except LLMError as exc:
                last = m["attempts"] >= TRIES or _NO_RETRY.search(str(exc))
                self._finish(message, "dead" if last else "queued", str(exc))
                if last:
                    self.store.event(f"A message to {m['receiver']} could not be handled: {exc}", "TASK_FAILED")
                    return exc
            except BaseException as exc:   # a bug must not leave the message marked as working
                self._finish(message, "dead", repr(exc))
                raise
            else:
                self._finish(message, "done")
                return reply
        return LLMError("This message was already handled.")

    def deliver(self, messages: list[int], handler, workers: int = 3) -> dict:
        """Handle messages in parallel, most urgent first. Returns {id: reply, or the LLMError after the last try}."""
        if not messages:
            return {}
        marks = ",".join("?" * len(messages))
        order = [r["id"] for r in self.store.rows(f"select id from messages where id in ({marks}) order by priority, id", *messages)]
        with ThreadPoolExecutor(max_workers=workers) as pool:
            return dict(zip(order, pool.map(lambda m: self._work(m, handler), order)))

    def recover(self) -> int:
        """At start: close work that was open when the app stopped. Whoever asked for it is no longer waiting."""
        with self.store.db() as con:
            count = con.execute("update messages set status='dead', error='The app was closed before this was finished.' "
                                "where status in ('queued', 'working')").rowcount
        if count:
            self.store.event(f"{count} unfinished messages from the last session were closed.", "SYSTEM_ALERT")
        return count
