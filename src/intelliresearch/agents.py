"""The agent registry, and the wrapper that measures each agent and gives it its current version."""
from __future__ import annotations

import copy
import re
import time

from .llm import LLMError
from .store import Store

# id: (name, what it does, tools, uses an AI model)
REPORT_AGENTS = {
    "planner": ("Planner", "Splits the question into smaller questions", "none", True),
    "reader": ("Readers", "Find claims and copy the exact proof", "documents", True),
    "checker": ("Checker", "Checks quotes and numbers with fixed rules", "documents", False),
    "repairer": ("Repairer", "Gives a rejected claim one second try", "documents", True),
    "skeptic": ("Skeptic", "Rejects claims that the proof does not support", "documents", True),
    "writer": ("Writer", "Writes the report from claims that passed", "checked claims", True),
    "gate": ("Final check", "Removes sentences without proof, with fixed rules", "checked claims", False),
    "quick": ("Quick answer", "Answers from the AI's own knowledge", "none", True),
    "coordinator": ("Coordinator", "Chooses specialists and joins their answers", "shared knowledge", True),
}
IMPROVABLE = ("planner", "reader", "repairer", "skeptic", "writer")   # the ones the fixed test can score

SPECIALISTS = {
    "sp-research": ("Research", "finding, comparing and weighing evidence"),
    "sp-data": ("Data science", "data cleaning, statistics, experiments and visualisation"),
    "sp-ml": ("Machine learning", "classical machine learning, features, evaluation and overfitting"),
    "sp-deep": ("Deep learning", "neural networks, training and modern AI models"),
    "sp-software": ("Software engineering", "design, code, testing, debugging and maintenance"),
    "sp-database": ("Databases", "data models, SQL, indexes, transactions and performance"),
    "sp-finance": ("Financial analysis", "financial statements, budgets and ratios, as general education and not personal advice"),
    "sp-quant": ("Quantitative analysis", "probability, risk models and time series, as general education and not personal advice"),
    "sp-security": ("Cybersecurity", "defending systems, secure design and privacy"),
    "sp-maths": ("Mathematics", "proofs, algebra, calculus and careful calculation"),
    "sp-business": ("Business intelligence", "metrics, dashboards, markets and decisions"),
    "sp-general": ("General reasoning", "everyday questions and joining several fields"),
}


def specialists(store: Store) -> dict[str, tuple[str, str]]:
    return SPECIALISTS | {r["id"]: (r["name"], r["focus"]) for r in store.rows("select * from specialists")}


def add_specialist(store: Store, name, focus) -> str:
    if not all(isinstance(v, str) and v.strip() for v in (name, focus)) or len(name) > 40 or len(focus) > 200:
        raise ValueError("Give the agent a name (up to 40 characters) and a field of work (up to 200).")
    name, focus = name.strip(), focus.strip()
    agent = "sp-" + re.sub(r"\W+", "-", name.lower()).strip("-")
    if agent in specialists(store) or name.lower() in {n.lower() for n, _ in specialists(store).values()}:
        raise ValueError(f"There is already an agent called {name}.")
    store.run("insert into specialists values(?,?,?)", agent, name, focus)
    store.event(f"New agent added: {name}.")
    return agent


def name_of(store: Store, agent: str) -> str:
    return REPORT_AGENTS[agent][0] if agent in REPORT_AGENTS else specialists(store).get(agent, (agent,))[0]


class Metered:
    """Wraps a model client. Adds each agent's approved extra instructions and model, and records every call.

    trial = {agent: {"extra": ..., "model": ...}} tests a change without saving it or counting the calls.
    """

    def __init__(self, llm, store: Store, run: str, trial: dict | None = None):
        self.llm, self.store, self.run, self.trial = llm, store, run, trial

    def ask(self, role: str, prompt: str) -> dict:
        now = self.store.active(role)
        if self.trial and role in self.trial:
            now = now | self.trial[role]
        llm = self.llm
        if now["model"]:
            llm = copy.copy(llm)
            llm.model = now["model"]
        if now["extra"]:
            prompt += f"\n\nExtra instructions. They never replace the rules above: {now['extra']}"
        local = getattr(llm, "local", None)
        if local is not None:
            local.tokens = 0
        start, error = time.monotonic(), ""
        try:
            return llm.ask(role, prompt)
        except LLMError as exc:
            error = str(exc)[:300]
            raise
        finally:
            if self.trial is None:
                used = getattr(local, "tokens", 0) if local is not None else 0
                model = getattr(llm, "model", "")
                self.store.call(self.run, role, model if isinstance(model, str) else "", now["version"],
                                time.monotonic() - start, used, error)
                if error:
                    self._undo_if_broken(role, now["version"])

    def _undo_if_broken(self, agent: str, version: int) -> None:
        """Three failures in a row on an updated version undo that update. Limits, provider and network trouble do not count."""
        if version == 1:
            return
        last = self.store.rows("select error from calls where agent=? and version=? order by id desc limit 3", agent, version)
        ours = [r for r in last if r["error"] and not re.search(r"HTTP (?:429|5\d\d)|Could not reach", r["error"])]
        if len(ours) == 3 and self.store.active(agent)["version"] == version:
            back = self.store.roll_back(agent)
            self.store.event(f"{name_of(self.store, agent)}: version {version} failed three times in a row, so version {back} is back.")


def record_report(store: Store, run: str, result) -> None:
    """Save what the agents passed to each other in one report, and share what passed."""
    board = result.board
    claims = [e for e in board.entries if e.type == "observation"]
    first, second = [e for e in claims if not e.repairs], [e for e in claims if e.repairs]
    rejected, admitted = board.rejected(), board.admitted()
    by_code = [e for e in rejected if not e.reason.startswith(("not_supported", "not_reviewed"))]
    by_skeptic = [e for e in rejected if e not in by_code]
    published = sum(len(s["sentences"]) for s in result.sections)
    store.message(run, "planner", "reader", "task", "Find answers to: " + " | ".join(s["content"] for s in board.signals))
    store.message(run, "reader", "checker", "result", f"{len(first)} claims with copied proof")
    if by_code:
        store.message(run, "checker", "repairer", "rejected", " | ".join(f"{e.id}: {e.reason}" for e in by_code))
    if second:
        store.message(run, "repairer", "checker", "result", f"{len(second)} corrected claims")
    store.message(run, "checker", "skeptic", "result", f"{len(claims) - len(by_code)} claims passed the fixed rules")
    if by_skeptic:
        store.message(run, "skeptic", "writer", "rejected", " | ".join(f"{e.id}: {e.reason}" for e in by_skeptic))
    store.message(run, "skeptic", "writer", "result", f"{len(admitted)} checked claims to use")
    store.message(run, "writer", "gate", "result", f"{published + len(result.dropped)} drafted sentences")
    if result.dropped:
        store.message(run, "gate", "writer", "rejected", " | ".join(d["reason"] for d in result.dropped))
    for e in rejected:
        store.problem(run, "skeptic" if e.reason.startswith("not_reviewed") else "repairer" if e.repairs else "reader", e.reason)
    for d in result.dropped:
        store.problem(run, "writer", d["reason"])
    for e in admitted:
        store.learn(e.content, e.evidence, e.document, run, bool(e.contradicts))
    store.event(f"Report finished: {len(admitted)} claims passed and were shared, {len(rejected)} rejected.")
