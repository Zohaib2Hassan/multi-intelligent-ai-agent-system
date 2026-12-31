"""The shared blackboard. Entries use the same JSON keys as Irys Stateful Swarms boards."""
from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Entry:
    id: str
    type: str                      # observation | gap
    content: str
    document: str | None = None
    evidence: str = ""
    worker: str = ""
    verified: bool | None = None   # None = not checked yet
    status: str = "active"         # active | rejected
    reason: str = ""               # why it was rejected
    proposed: bool = False         # the source plans or suggests this; it does not say it was done
    contradicts: list[str] = field(default_factory=list)
    repairs: str | None = None     # id of the rejected claim this one is a second try for
    addresses_signals: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "id": self.id, "type": self.type, "content": self.content,
            "source": {"document": self.document, "section": None, "evidence": self.evidence},
            "created_by": {"worker_id": self.worker, "description": "", "iteration": 1},
            "verified": self.verified, "status": self.status, "reason": self.reason,
            "tags": ["proposed"] if self.proposed else [],
            "repairs": self.repairs, "contradicts": self.contradicts, "addresses_signals": self.addresses_signals,
        }


class Board:
    def __init__(self, question: str, documents: dict[str, str]):
        self.question = question
        self.documents = documents
        self.note = ""   # extra guidance for the planner, readers and writer; not part of the question
        self.entries: list[Entry] = []
        self.signals: list[dict] = []
        self._lock = threading.Lock()

    def add(self, type: str, content: str, **fields) -> Entry:
        with self._lock:
            entry = Entry(id=f"e{len(self.entries) + 1}", type=type, content=content, **fields)
            self.entries.append(entry)
            return entry

    def reject(self, entry: Entry, reason: str) -> None:
        entry.verified, entry.status, entry.reason = False, "rejected", reason

    def admitted(self) -> list[Entry]:
        return [e for e in self.entries
                if e.type == "observation" and e.status == "active" and e.verified is True]

    def rejected(self) -> list[Entry]:
        return [e for e in self.entries if e.status == "rejected"]

    def gaps(self) -> list[Entry]:
        return [e for e in self.entries if e.type == "gap"]

    @classmethod
    def load_checked(cls, path: Path, question: str) -> "Board":
        """The claims that passed in a saved report, ready for another question. Source texts are not saved, only titles."""
        data = json.loads(path.read_text(encoding="utf-8"))
        board = cls(question, {d["name"]: d.get("title", "") for d in data["documents"]})
        for e in data["entries"]:
            if e["type"] == "observation" and e["status"] == "active" and e["verified"] is True:
                board.entries.append(Entry(
                    e["id"], e["type"], e["content"], e["source"]["document"], e["source"]["evidence"], verified=True,
                    contradicts=e["contradicts"], proposed="proposed" in e.get("tags", [])))
        return board

    def save(self, path: Path) -> None:
        data = {
            "task_instruction": self.question,
            "documents": [{"name": n, "size_bytes": len(t.encode("utf-8")),
                           "title": next((s.strip() for s in t.splitlines() if s.strip()), "")[:200]}
                          for n, t in self.documents.items()],
            "entries": [e.to_dict() for e in self.entries],
            "signals": self.signals,
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
