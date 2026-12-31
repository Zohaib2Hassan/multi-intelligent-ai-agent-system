import json, sys, tempfile, threading, time, unittest
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).parents[1] / "src"))
from intelliresearch import demo, improve
from intelliresearch.agents import FILE_AGENTS, Metered, SEARCH_AGENTS, SPECIALISTS, add_specialist, record_report
from intelliresearch.app import App
from intelliresearch.llm import LLMError
from intelliresearch.store import Store
from intelliresearch.swarm import research
from intelliresearch.team import ask_team
import test_app


class Fake:
    """Replies by agent. A reply can be a function of the prompt, or an error."""
    model = "base"
    def __init__(self, **replies): self.replies, self.seen = replies, []
    def ask(self, role, prompt):
        self.seen.append((role, self.model, prompt))
        reply = self.replies[role.replace("-", "_")]
        reply = reply(prompt) if callable(reply) else reply
        if isinstance(reply, Exception): raise reply
        return reply


def graded(points, mistakes=()): return {"points": points, "missed": [], "mistakes": list(mistakes)}


class Ecosystem(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.store = Store(self.folder / "system.db")

    def events(self): return " ".join(r["text"] for r in self.store.rows("select text from events"))

    def report(self):
        result = research(demo.QUESTION, demo.SOURCES, Metered(demo.ScriptedLLM(), self.store, "r1"))
        record_report(self.store, "r1", result)
        return result

    def test_a_report_records_calls_messages_and_only_checked_facts(self):
        self.report()
        calls = {r["agent"]: r["n"] for r in self.store.rows("select agent, count(*) n from calls group by agent")}
        self.assertEqual((calls["planner"], calls["reader"], calls["writer"]), (1, 2, 1))
        pairs = {(m["sender"], m["receiver"]) for m in self.store.rows("select * from messages")}
        self.assertTrue({("planner", "reader"), ("reader", "checker"), ("skeptic", "writer"), ("gate", "writer")} <= pairs)
        facts = self.store.rows("select * from knowledge")
        self.assertEqual(len(facts), 3)
        self.assertNotIn("330", str([(f["claim"], f["quote"]) for f in facts]))   # not the times, which hold random digits
        self.assertEqual(sum(f["disputed"] for f in facts), 2)
        self.report()   # the same facts again are updated, not copied
        self.assertEqual(len(self.store.rows("select * from knowledge")), 3)

    def test_team_delegates_reviews_and_joins(self):
        self.report()
        fact = self.store.recall("How much revenue was reported in 2025?")[0]["id"]
        coordinator = iter([{"team": [{"agent": "sp-finance", "task": "Revenue"}, {"agent": "sp-data", "task": "Trend"},
                                      {"agent": "boss", "task": "x"}]}, {"answer": "Joined.", "open": ["One point"]}])
        llm = Fake(coordinator=lambda p: next(coordinator),
                   sp_finance=lambda p: {"objections": [{"agent": "sp-data", "problem": "Wrong year"}, {"agent": "sp-finance", "problem": "self"}]}
                       if "colleagues" in p else {"answer": "It grew.", "facts": [fact, 999]},
                   sp_data=lambda p: {"objections": []} if "colleagues" in p else {"answer": "Up."})
        reply = ask_team("How much revenue was reported in 2025?", Metered(llm, self.store, "t1"), self.store, "t1")
        self.assertEqual((reply["answer"], reply["open"], [m["name"] for m in reply["team"]]),
                         ("Joined.", ["One point"], ["Financial analysis", "Data science"]))
        self.assertEqual(reply["objections"], [{"from": "Financial analysis", "about": "Data science", "problem": "Wrong year"}])
        self.assertEqual(len(reply["facts"]), 1)   # an invented fact id is ignored
        self.assertIn("Wrong year", llm.seen[-1][2])
        self.assertEqual(self.store.rows("select count(*) n from messages where run='t1' and kind='objection'")[0]["n"], 1)

    def test_team_survives_one_failure_but_not_all(self):
        def team(bad_too):
            c = iter([{"team": [{"agent": "sp-finance"}, {"agent": "sp-data"}]}, {"answer": "Joined."}])
            return Fake(coordinator=lambda p: next(c), sp_finance=LLMError("down"), sp_data=LLMError("down") if bad_too else {"answer": "Up."})
        self.assertEqual(ask_team("Q?", team(False), self.store, "t")["missing"], ["Financial analysis"])
        with self.assertRaises(LLMError): ask_team("Q?", team(True), self.store, "t")

    def test_versions_change_prompt_and_model_and_can_go_back(self):
        llm = Fake(writer={"sections": []})
        Metered(llm, self.store, "a").ask("writer", "P")
        self.store.new_version("writer", "Be short.", "better", "n")
        self.store.new_version("writer", "Be kind.", "better", "n")
        seen = []
        with mock.patch.object(Fake, "ask", lambda s, r, p: seen.append((s.model, p)) or {}):
            Metered(llm, self.store, "a").ask("writer", "P")
        self.assertEqual((llm.seen[0][1:], seen[0][0], "Be kind." in seen[0][1], llm.model), (("base", "P"), "better", True, "base"))
        self.assertEqual([self.store.roll_back("writer"), self.store.active("writer")["extra"], self.store.roll_back("writer")], [2, "Be short.", 1])
        with self.assertRaises(ValueError): self.store.roll_back("writer")

    def test_a_broken_update_is_undone(self):
        for error, back in (("HTTP 429", 2), ("busy (HTTP 503)", 2), ("bad JSON", 1)):
            store = Store(self.folder / f"{error[:4]}.db")
            store.new_version("writer", "x", "", "n")
            for _ in range(3):
                with self.assertRaises(LLMError): Metered(Fake(writer=LLMError(error)), store, "a").ask("writer", "P")
            self.assertEqual(store.active("writer")["version"], back, error)

    def test_change_needs_a_better_score_and_a_person(self):
        self.store.problem("r", "reader", "number_mismatch: SECRET words from a document")
        llm = Fake(coordinator={"instruction": "Copy numbers exactly."})
        for scores, state in (((5, 5), "failed"), ((5, 7), "waiting")):
            with mock.patch.object(improve, "trial", side_effect=[(graded(s), 1) for s in scores]):
                improve.improve("reader", llm, self.store)
            self.assertEqual(self.store.rows("select state from proposals order by id desc")[0]["state"], state)
        self.assertNotIn("SECRET", llm.seen[0][2])
        with mock.patch.object(improve, "trial", side_effect=[(graded(5), 1), (graded(7, ["x"]), 1)]):
            improve.improve("reader", llm, self.store)
        self.assertEqual([r["state"] for r in self.store.rows("select state from proposals")], ["failed", "waiting", "failed"])
        self.assertEqual(self.store.active("reader")["version"], 1)   # nothing changes without approval
        with self.assertRaises(ValueError): improve.decide(self.store, 1, True)
        improve.decide(self.store, 2, True)
        self.assertEqual(self.store.active("reader")["extra"], "Copy numbers exactly.")
        with self.assertRaises(ValueError): improve.decide(self.store, 2, True)
        with mock.patch.object(improve, "trial", return_value=(graded(len(improve.EXPECTED)), 1)):
            self.assertIn("top score", improve.improve("reader", llm, self.store)["text"])
        for agent in ("checker", "gate", "sp-data", None):
            with self.assertRaises(ValueError): improve.improve(agent, llm, self.store)

    def test_score_finds_missing_facts_and_traps(self):
        def result(*lines): return mock.Mock(sections=[{"sentences": [{"text": t} for t in lines]}])
        good = result("The ferry carried 214,000 passengers, up from 198,000.", "Night service ended because of low demand.", "Pier 3 repairs took 6 weeks.",
                      "It plans to buy two electric boats if a grant is approved.", "71 percent were satisfied and 18% asked for later boats.", "The board recommends a Friday boat.")
        self.assertEqual(improve.score(good), {"points": 9, "missed": [], "mistakes": []})
        bad = improve.score(result("It will buy two electric boats.", "A Friday boat starts."))
        self.assertEqual((bad["points"], len(bad["missed"]), len(bad["mistakes"])), (-2, 7, 2))

    def test_new_models_are_found_tested_and_never_used_by_themselves(self):
        llm = mock.Mock(list_models=lambda: ["g-1", "g-1-tts"])
        self.assertEqual(improve.check_models(llm, self.store), [])
        llm.list_models = lambda: ["g-1", "g-2", "g-2-image"]
        self.assertEqual(improve.check_models(llm, self.store), ["g-2"])
        with self.assertRaises(ValueError): improve.test_model("writer", "made-up", llm, self.store)
        with mock.patch.object(improve, "trial", side_effect=[(graded(8), 9), (graded(8), 5)]):
            improve.test_model("writer", "g-2", llm, self.store)
        self.assertEqual(self.store.active("writer")["model"], "")
        improve.decide(self.store, 1, True)
        self.assertEqual(self.store.active("writer")["model"], "g-2")

    def test_schedule(self):
        self.assertEqual(improve.due(self.store), ["models", "review"])
        for name in ("models_checked", "reviewed"): self.store.set(name, str(time.time()))
        self.assertEqual(improve.due(self.store), [])
        self.assertEqual(improve.due(self.store, time.time() + 7 * 3600), ["models"])
        self.store.set("model_hours", "0")
        self.assertEqual(improve.due(self.store, time.time() + 25 * 3600), ["review"])

    def test_added_agent_joins_the_team(self):
        self.assertEqual(add_specialist(self.store, "Law", "contracts"), "sp-law")
        for name, focus in (("law", "x"), ("Databases", "x"), ("", "x"), ("A" * 41, "x"), (5, "x")):
            with self.assertRaises(ValueError): add_specialist(self.store, name, focus)
        c = iter([{"team": [{"agent": "sp-law", "task": "T"}]}, {"answer": "A"}])
        self.assertEqual(ask_team("Q?", Fake(coordinator=lambda p: next(c), sp_law={"answer": "L"}), self.store, "t")["team"][0]["name"], "Law")

    def test_backup(self):
        self.store.event("kept")
        self.store.backup()
        self.assertEqual(Store(self.folder / "system-backup.db").rows("select text from events")[0]["text"], "kept")


class ControlPage(test_app.LocalApp):
    """Runs every app test again, and these."""
    def test_control_page(self):
        self.assertIn("Your agents", self.call("GET", "/system")[1])
        self.assertEqual(self.call("GET", "/system/data", Host="evil.example")[0], 403)
        self.assertEqual(self.call("POST", "/system/forget", {"all": True}, Origin="https://evil.example")[0], 403)
        data = self.call("GET", "/system/data")[1]
        self.assertEqual(len(data["agents"]), 10 + len(SPECIALISTS) + len(SEARCH_AGENTS) + len(FILE_AGENTS))
        self.assertEqual(sum(a["calls"] for a in data["agents"]), 0)
        self.assertEqual(self.call("POST", "/system/add", {"name": "Law", "focus": "contracts"})[0], 200)
        self.call("POST", "/research", {"question": demo.QUESTION, "files": test_app.FILES}); self.finish()
        data = self.call("GET", "/system/data")[1]
        self.assertEqual((data["facts"], data["agents"][0]["calls"], len(data["agents"])), (3, 1, 32))
        self.call("POST", "/demo", {}); self.finish()   # scripted demo work is not counted
        self.assertEqual(self.call("GET", "/system/data")[1]["agents"][0]["calls"], 1)
        self.assertEqual(self.call("POST", "/system/forget", {"all": True})[0], 200)
        self.assertEqual(self.call("GET", "/system/data")[1]["facts"], 0)
        for action, body in (("nothing", {}), ("approve", {"id": "1"}), ("approve", {"id": 1}), ("schedule", {"hours": 1}),
                             ("roll-back", {"agent": "x"}), ("roll-back", {"agent": "writer"}), ("forget", {}), ("add", {})):
            self.assertEqual(self.call("POST", f"/system/{action}", body)[0], 400, action)

    def test_only_one_background_task(self):
        go = threading.Event()
        self.app.work("Busy", lambda: go.wait(5) and {"text": "Done"})
        with self.assertRaises(ValueError): self.app.work("Second", lambda: {"text": ""})
        go.set()
        for _ in range(100):
            if self.app.task["state"] == "done": break
            time.sleep(0.02)
        self.assertEqual(self.app.task["text"], "Done")


if __name__ == "__main__": unittest.main()
