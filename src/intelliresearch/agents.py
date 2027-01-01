"""The agent registry, and the wrapper that measures each agent and gives it its current version."""
from __future__ import annotations

import copy
import re
import time

from . import providers
from .llm import ChatLLM, ClaudeLLM, LLMError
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
    "router": ("Search planner", "Decides whether a question needs a search, and where", "none", True),
    "coordinator": ("Coordinator", "Chooses specialists and joins their answers", "shared knowledge", True),
}
SEARCH_AGENTS = {
    "find-world": ("World news", "Finds the important events of each day", "Wikipedia, Current events"),
    "find-news": ("News search", "Finds announcements and news, then opens the original pages", "Hacker News links"),
    "find-releases": ("Release search", "Finds software versions and support dates", "endoflife.date"),
    "find-papers": ("Paper search", "Finds scientific papers", "arXiv and Europe PMC"),
    "find-code": ("Code search", "Finds software projects and their instructions", "GitHub"),
    "find-wikipedia": ("Background search", "Finds background information", "Wikipedia"),
    "find-web": ("Web search", "Searches all websites", "Tavily"),
    "google": ("Google Search", "Shows Gemini's own answer with Google Search next to the checked answer", "Google Search"),
}
FILE_AGENTS = {
    "file-answerer": ("File answerer", "Answers from your uploaded files with exact quotes", True),
    "file-checker": ("File checker", "Looks at each sentence and its quotes again, and rejects what they do not prove", True),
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
    store.event(f"New agent added: {name}.", "AGENT_CREATED")
    return agent


def on_duty(store: Store) -> dict[str, tuple[str, str]]:
    away = store.paused()
    return {a: p for a, p in specialists(store).items() if a not in away}


def set_paused(store: Store, agent, pause: bool) -> None:
    """Only specialists can rest. A report without one of its checkers would not be safe."""
    if agent not in specialists(store):
        raise ValueError("Only specialists can be paused, because every report needs all of its own agents.")
    if pause and set(on_duty(store)) <= {agent}:
        raise ValueError("At least one specialist must stay active.")
    store.run("insert or ignore into paused values(?)" if pause else "delete from paused where agent=?", agent)
    store.event(f"{name_of(store, agent)} is {'paused' if pause else 'active again'}.", "AGENT_STOPPED" if pause else "AGENT_STARTED")


def name_of(store: Store, agent: str) -> str:
    if agent in SEARCH_AGENTS:
        return SEARCH_AGENTS[agent][0]
    if agent in FILE_AGENTS:
        return FILE_AGENTS[agent][0]
    return REPORT_AGENTS[agent][0] if agent in REPORT_AGENTS else specialists(store).get(agent, (agent,))[0]


_PROVIDER_TROUBLE = re.compile(r"HTTP (?:40[1-4]|429|5\d\d)|Could not reach|not connected|no credit left")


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
        if isinstance(llm, ClaudeLLM) and not providers.split(now["model"])[0]:
            now = now | {"model": ""}   # the person chose Claude, so a Gemini model set for one agent waits
        if now["model"]:
            llm = self._with_model(now["model"])
        if now["extra"]:
            prompt += f"\n\nExtra instructions. They never replace the rules above: {now['extra']}"
        backup = "" if self.trial is not None else self.store.setting("backup_model", "")
        if backup and hasattr(llm, "tries"):
            llm = copy.copy(llm)
            llm.tries = 2   # do not wait long when another model can help
        try:
            return self._call(llm, role, prompt, now["version"])
        except LLMError as exc:
            if not backup or backup == now["model"] or not _PROVIDER_TROUBLE.search(str(exc)):
                raise
            self.store.event(f"{name_of(self.store, role)}: the AI provider failed, so {backup} was used.", "SYSTEM_ALERT")
            return self._call(self._with_model(backup), role, prompt, now["version"])

    def _with_model(self, model: str):
        """The same agent on another model, or another provider."""
        if providers.split(model)[0]:
            llm = providers.client(model)
        else:
            llm = copy.copy(ChatLLM.from_env() if isinstance(self.llm, ClaudeLLM) else self.llm)   # never send a model name to the wrong provider
            llm.model, llm.left_out = model, set()
        llm.timeout = getattr(self.llm, "timeout", 60)
        return llm

    def _call(self, llm, role: str, prompt: str, version: int) -> dict:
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
                self.store.call(self.run, role, model if isinstance(model, str) else "", version,
                                time.monotonic() - start, used, error)
                if error:
                    self._undo_if_broken(role, version)

    def _undo_if_broken(self, agent: str, version: int) -> None:
        """Three failures in a row on an updated version undo that update. Limits, provider and network trouble do not count."""
        if version == 1:
            return
        last = self.store.rows("select error from calls where agent=? and version=? order by id desc limit 3", agent, version)
        ours = [r for r in last if r["error"] and not _PROVIDER_TROUBLE.search(r["error"])]
        if len(ours) == 3 and self.store.active(agent)["version"] == version:
            back = self.store.roll_back(agent)
            self.store.event(f"{name_of(self.store, agent)}: version {version} failed three times in a row, so version {back} is back.", "AGENT_UPDATED")


def record_report(store: Store, run: str, result, about: dict[str, dict] | None = None) -> None:
    """Save what the agents passed to each other in one report, and share what passed. about: link, date and expiry of each web document."""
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
        store.learn(e.content, e.evidence, e.document, run, bool(e.contradicts), **(about or {}).get(e.document, {}))
    store.event(f"Report finished: {len(admitted)} claims passed and were shared, {len(rejected)} rejected.", "TASK_COMPLETED")
    if admitted:
        store.event(f"{len(admitted)} checked facts are in the shared knowledge.", "KNOWLEDGE_UPDATED")
