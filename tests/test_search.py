import json, os, sqlite3, sys, tempfile, threading, time, unittest
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).parents[1] / "src"))
import test_app
from intelliresearch import demo, search
from intelliresearch.llm import LLMError
from intelliresearch.report import render
from intelliresearch.search import Found
from intelliresearch.store import MIGRATIONS, SCHEMA, Store

ARXIV = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>http://arxiv.org/abs/1.2v1</id><title>A
 title</title><published>2026-12-01T00:00:00Z</published><summary>Some &lt;b&gt;summary&lt;/b&gt; text.</summary></entry></feed>"""
PAGES = [Found("news", "annual-report.txt", "https://northwind.example/annual-report.txt", "1 March 2026", demo.SOURCES["annual-report.txt"]),
         Found("news", "Note", "https://bank.example/analyst-note.txt", "", demo.SOURCES["analyst-note.txt"])]


class futures_one:
    """Runs one thing after the other, so a test knows the order."""
    def __enter__(self): return self
    def __exit__(self, *_): pass
    def map(self, go, items): return [go(i) for i in items]


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.store = Store(self.folder / "system.db")
        search._cache.clear(); search._rules.clear()

    def finders(self, **new):
        p = mock.patch.dict(search._FIND, {k: (v if callable(v) else lambda q, r, v=v: [Found(**vars(f)) for f in v]) for k, v in new.items()})
        p.start(); self.addCleanup(p.stop)


class Deciding(Base):
    def route(self, question, **reply): return search.route(question, mock.Mock(ask=lambda role, prompt: reply))

    def test_common_knowledge_is_not_searched(self):
        self.assertEqual(self.route("What is 2+2?", kind="general", searches=[])["searches"], [])

    def test_code_overrules_the_planner_when_facts_change(self):
        for q in ("What is the latest Gemini model?", "Bitcoin price?", "Which version of Python is best?" , "Who won in 2026?"):
            plan = self.route(q, kind="general", searches=[])
            self.assertTrue(plan["recent"] and plan["searches"], q)
        self.assertEqual(self.route("latest Gemini model?", kind="general")["searches"][0]["query"], "Gemini model")
        self.assertEqual(search.keywords("latest AI agents 2026"), "AI agents")

    def test_strange_replies_are_cleaned(self):
        good = {"source": "papers", "query": " a  b "}
        plan = self.route("Why?", kind=7, searches=[good, good, {"source": "shell", "query": "rm"}, "x", {"source": "news", "query": 3}])
        self.assertEqual(plan["searches"], [{"source": "papers", "query": "a b"}])
        many = [{"source": "papers", "query": str(i)} for i in range(9)]
        self.assertEqual(len(self.route("Why?", kind="complex", searches=many)["searches"]), search.MAX_SEARCHES)
        self.assertTrue(self.route("Why is it?", kind="research", searches="none")["searches"])

    def test_web_search_only_with_a_key(self):
        for env, there in (({}, False), ({"TAVILY_API_KEY": "k"}, True)):
            with mock.patch.dict(os.environ, env):
                if not env: os.environ.pop("TAVILY_API_KEY", None)
                self.assertEqual("web" in search.available(), there)


class Reading(Base):
    def reply(self, answers):
        def get(url, body=None, headers=None, timeout=20):
            for part, answer in answers.items():
                if part in url:
                    if isinstance(answer, Exception): raise answer
                    return answer if isinstance(answer, bytes) else json.dumps(answer).encode()
            raise LLMError("x refused the search (HTTP 404).")
        return mock.patch.object(search, "_get", side_effect=get)

    def test_papers_and_one_library_down(self):
        pmc = {"resultList": {"result": [{"source": "MED", "id": "5", "title": "T", "firstPublicationDate": "2026-05-03", "abstractText": "<h4>Aim</h4> x"}]}}
        with self.reply({"arxiv": ARXIV, "ebi": pmc}): found = search._papers("a b", True)
        self.assertEqual([(f.title, f.url, f.published, f.text) for f in found],
                         [("A title", "https://arxiv.org/abs/1.2v1", "1 December 2026", "Some summary text."),
                          ("T", "https://europepmc.org/article/MED/5", "3 May 2026", "Aim x")])
        down = LLMError("x refused the search (HTTP 503).")
        with self.reply({"arxiv": down, "ebi": pmc}): self.assertEqual(len(search._papers("a", False)), 1)
        with self.reply({"arxiv": down, "ebi": down}), self.assertRaises(LLMError): search._papers("a", False)

    def test_releases(self):
        cycle = {"cycle": "3.15", "releaseDate": "2026-10-09", "eol": "2031-10-31", "latest": "3.15.3", "latestReleaseDate": "2026-12-08"}
        with self.reply({"all.json": ["python", "node-js"], "python.json": [cycle, {"cycle": "1", "releaseDate": "2000-01-01", "eol": True}]}):
            f = search._releases("Python programming", True)[0]
            self.assertIn("The latest version of python 3.15 is 3.15.3, released on 8 December 2026.", f.text)
            self.assertEqual((f.mark, search._releases("gemini", True)), ("3.15.3", []))

    def test_world_news_is_from_these_days(self):
        day, asked = search._day(search.datetime.now().date()), []
        page = ('<div>{0}, 2027 (2027-01-01) (Friday)</div><h3>Disasters</h3><ul><li><a>Floods in Pakistan</a><ul><li>Ten people are rescued after a river rises in the north. (Dawn)</li></ul></li>'
                '<li>A <b>new bridge</b> opens between two towns after nine years of work. (Reuters) (AP)</li><li>A third event of the day is long enough to count. (BBC)</li></ul>')
        def get(url, **_):
            asked.append(url)
            return json.dumps({"parse": {"text": page}} if len(asked) != 2 else {"error": {"code": "missingtitle"}}).encode()
        with mock.patch.object(search, "_get", side_effect=get), mock.patch.object(search, "ThreadPoolExecutor", lambda n: futures_one()):
            found = search._world("today's important news in the world", True)
            self.assertEqual((found[0].published, found[0].text.splitlines()[1]), (day, f"{day}: A new bridge opens between two towns after nine years of work. (Reuters) (AP)"))
            self.assertEqual((len(asked), len(found), found[0].text.count("\n")), (3, 2, 2))   # a missing day is left out, and the date line is no event
            asked.clear(); found = search._world("pakistan", True)   # the word is only in the heading of the event
            self.assertEqual((len(asked), found[0].text), (7, f"{day}: Ten people are rescued after a river rises in the north. (Dawn)"))

    def test_questions_about_news_use_the_daily_events(self):
        plan = {"kind": "general", "searches": [{"source": "news", "query": "top headlines"}]}
        ask = lambda q: [(s["source"], s["query"]) for s in search.route(q, mock.Mock(ask=lambda *a: plan))["searches"]]
        for q in ("today important new in the world", "What happened today?", "latest news", "Top headlines this week"): self.assertEqual(ask(q), [("world", "today")], q)
        self.assertEqual(ask("Pakistan news today"), [("world", "pakistan"), ("news", "top headlines")])
        for q in ("What is new in Python 3.15?", "latest version of nodejs"): self.assertNotIn("world", [s for s, _ in ask(q)], q)

    def test_news_links_are_safe_and_newest_first(self):
        hits = [{"title": "Old", "url": "https://a.example/1", "points": 900, "created_at": "2026-11-01T0"},
                {"title": "New", "url": "https://a.example/2", "points": 90, "created_at": "2026-12-01T0"},
                {"title": "Bad", "url": "javascript:alert(1)", "points": 999, "created_at": "2026-12-02T0"}, {"title": "No link"}]
        with self.reply({"hn.algolia": {"hits": hits}}):
            self.assertEqual([f.title for f in search._news("latest ai", True)], ["New", "Old"])
            self.assertEqual([f.title for f in search._news("ai", False)], ["Old", "New"])

    def test_the_web_key_goes_only_to_its_service(self):
        with mock.patch.dict(os.environ, {"TAVILY_API_KEY": "SECRET"}), \
             self.reply({"tavily": {"results": [{"title": "T", "url": "https://x.example/a", "raw_content": "body", "published_date": "Tue, 11 Mar 2025 17:00:00 GMT"},
                                                {"title": "B", "url": "file:///c:/x", "content": "no"}]}}) as get:
            self.assertEqual([(f.url, f.published, f.text) for f in search._web("q", True)], [("https://x.example/a", "11 March 2025", "body")])
        self.assertTrue(get.call_args.args[0].startswith("https://api.tavily.com/"))

    def test_robots_rules(self):
        page = "https://x.example/private/1"
        for rules, expected in ((("r", "User-agent: *\nDisallow: /private"), False), (("r", "User-agent: *\nDisallow: /other"), True),
                                (ValueError("The website refused the request (HTTP 404)."), True),
                                (ValueError("The website refused the request (HTTP 503)."), False),
                                (ValueError("The page could not be opened: timed out"), False)):
            with mock.patch.object(search, "fetch", **({"side_effect": rules} if isinstance(rules, Exception) else {"return_value": rules})), mock.patch("time.sleep"):
                search._rules.clear()
                self.assertEqual(search.allowed(page), expected, rules)

    def test_a_dropped_connection_is_tried_again(self):
        with mock.patch.object(search, "fetch", side_effect=[ValueError("The page could not be opened: EOF"), ("n", "text")]), mock.patch("time.sleep"):
            self.assertEqual(search._page("https://x.example"), "text")

    def test_long_pages_keep_exact_words(self):
        lines = [f"Paragraph number {i} talks about nothing special at all here." for i in range(400)] + ["The zebra budget is 42 million dollars in total this year."]
        short = search.shorten("\n".join(lines), "zebra budget?", 2000)
        self.assertLessEqual(len(short), 2000)
        self.assertIn(lines[-1], short); self.assertTrue(all(p in lines for p in short.split("\n")))


class Gathering(Base):
    def test_agents_work_and_failures_are_named(self):
        def broken(q, r): raise LLMError("arxiv refused the search (HTTP 503).")
        def changed(q, r): raise KeyError("items")
        self.finders(news=PAGES, papers=broken, code=changed)
        plan = {"recent": True, "searches": [{"source": s, "query": "q"} for s in ("news", "papers", "code")]}
        found, failed = search.gather("q", plan, self.store, "r")
        self.assertEqual(([f.title for f in found], failed), (["annual-report.txt", "Note"], ["code", "papers"]))
        calls = {r["agent"]: r["error"] for r in self.store.rows("select agent, error from calls")}
        self.assertEqual({a for a, e in calls.items() if e}, {"find-papers", "find-code"})
        self.assertEqual({r["status"] for r in self.store.rows("select status from messages where receiver='find-news'")}, {"done"})

    def test_same_page_once_and_blocked_pages_left_out(self):
        text = "x " * 100
        self.finders(papers=[Found("papers", "A", "https://arxiv.org/abs/1v1", "", text)], web=[Found("web", "A2", "https://arxiv.org/abs/1v2/", "", text)],
                     news=[Found("news", "Blocked", "https://b.example/")])
        with mock.patch.object(search, "allowed", return_value=False), mock.patch.object(search, "fetch") as fetch:
            found, _ = search.gather("q", {"recent": False, "searches": [{"source": s, "query": "q"} for s in ("papers", "web", "news")]}, self.store, "r")
        self.assertEqual([f.title for f in found], ["A"]); fetch.assert_not_called()

    def test_old_web_facts_are_not_reused(self):
        for claim, expires in (("solar panel price fresh", time.time() + 99), ("solar panel price stale", time.time() - 1), ("solar panel price file", 0)):
            self.store.learn(claim, "q", claim, "r", False, "https://x.example", "", expires)
        self.assertEqual({f["claim"].split()[-1] for f in self.store.recall("solar panel price")}, {"fresh", "file"})


class Following(Base):
    def test_only_new_things_are_reported(self):
        first, second = [Found("news", "One", "https://a.example/1")], [Found("news", "Two", "https://a.example/2")]
        now, state = time.time(), {"found": first}
        def find(q, r):
            if isinstance(state["found"], Exception): raise state["found"]
            return state["found"]
        self.finders(news=find)
        search.watch(self.store, "news", " ai ", 24)
        day, look = 86400, lambda t: search.check_watches(self.store, now + t)
        self.assertEqual((look(0), look(60)), (0, 0))
        state["found"] = LLMError("down (HTTP 503)")
        self.assertEqual(look(day), 0)
        state["found"] = second + first
        self.assertEqual((look(day + 60), look(2 * day), look(3 * day)), (0, 1, 0))   # not again before the next day
        self.assertIn("New for ai: Two (https://a.example/2)", [e["text"] for e in self.store.events_after(0)])
        for bad in (("web", "x y", 24), ("news", "x", 24), ("news", "ok", 5), ("news", 3, 24)):
            with self.assertRaises(ValueError): search.watch(self.store, *bad)


class Google(Base):
    GOOD = {"candidates": [{"content": {"parts": [{"text": "PRIVATE ANSWER"}]}, "groundingMetadata": {"searchEntryPoint": {"renderedContent": "<b>s</b>"},
            "groundingChunks": [{"web": {"uri": "https://g.example/1", "title": "g"}}, {"web": {"uri": "javascript:x"}}, {}]}}], "usageMetadata": {"totalTokenCount": 9}}

    def test_answer_is_shown_but_never_saved(self):
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "SECRET"}), mock.patch.object(search, "_get", return_value=json.dumps(self.GOOD).encode()):
            self.assertFalse(search.google_on(self.store))
            self.assertEqual(search.google("q", self.store, "r"), {"text": "PRIVATE ANSWER", "links": [{"title": "g", "url": "https://g.example/1"}], "suggestions": "<b>s</b>"})
        self.assertNotIn(b"PRIVATE ANSWER", self.store.path.read_bytes())

    def test_plan_without_google_search(self):
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "SECRET"}):
            for bad in (LLMError("g refused the search (HTTP 429)."), None):
                with mock.patch.object(search, "_get", side_effect=bad, return_value=b"{}"): self.assertIsNone(search.google("q", self.store, "r"))
        self.assertIn("not included in your Gemini plan", self.store.rows("select text from events order by id")[0]["text"])
        self.assertNotIn("SECRET", str(self.store.rows("select * from calls") + self.store.rows("select * from events")))


class Scripted(demo.ScriptedLLM):
    kind, empty = "current", False
    def ask(self, role, prompt):
        if role == "router": return {"kind": self.kind, "searches": [{"source": "news", "query": "northwind"}] if self.kind != "general" else []}
        if role == "quick": return {"answer": "QUICK"}
        if role == "reader" and self.empty: return {"claims": []}
        return super().ask(role, prompt)


class WholePath(Base):
    call, finish = test_app.LocalApp.call, test_app.LocalApp.finish
    def setUp(self):
        super().setUp()
        test_app.LocalApp.setUp(self)
        self.app.make_llm = Scripted
        Scripted.kind, Scripted.empty = "current", False
        self.finders(news=PAGES)

    def ask(self, question="How did Northwind Solar perform?"):
        self.assertEqual(self.call("POST", "/search", {"question": question})[0], 202)
        return self.finish()

    def test_answer_with_links(self):
        job = self.ask()
        self.assertEqual((job["state"], job["passed"], job["rejected"], job["removed"], job["failed"]), ("done", 3, 3, 1, []))
        self.assertEqual([s["cites"] for part in job["sections"] for s in part["sentences"]], [[1], [2], [1]])
        self.assertEqual([(s["url"], s["used"]) for s in job["sources"]], [(PAGES[0].url, True), (PAGES[1].url, True)])
        self.assertEqual(len(job["disagree"]), 1)
        self.assertNotIn("quick", job)
        page = self.call("GET", f"/report/{job['report']}")[1]
        self.assertIn(f'<a href="{PAGES[0].url}" target="_blank" rel="noopener noreferrer">', page)
        data = self.call("GET", "/system/data")[1]
        self.assertEqual((data["searches"][0]["passed"], len(json.loads(data["searches"][0]["sources"]))), (3, 2))
        self.assertTrue(all(k["url"].startswith("https://") and k["expires"] > time.time() for k in data["knowledge"]))

    def test_no_search_no_proof_and_no_sources(self):
        Scripted.kind = "general"
        self.assertEqual({k: v for k, v in self.ask("What is 2+2?").items() if k in ("quick", "note", "sources")}, {"quick": "QUICK", "note": ""})
        Scripted.kind, Scripted.empty = "current", True
        job = self.ask()
        self.assertEqual((job["quick"], job["note"], job["sections"]), ("QUICK", "The sources did not prove an answer.", []))
        self.finders(news=[])
        job = self.ask()
        self.assertEqual((job["quick"], job["note"], "sources" in job), ("QUICK", "No source could be read.", False))

    def test_google_answer_is_delivered_once(self):
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "k"}), mock.patch.object(search, "google", return_value={"text": "G", "links": [], "suggestions": ""}):
            self.assertEqual(self.call("POST", "/system/google", {"on": True})[0], 200)
            self.assertEqual(self.ask()["google"]["text"], "G")
        self.assertNotIn("google", self.call("GET", "/status")[1])

    def test_bad_requests(self):
        for path, body in (("/search", {"question": " "}), ("/search", {"question": "x", "role": "king"}), ("/system/google", {"on": 1}),
                           ("/system/watch", {"source": "web", "query": "abc", "hours": 24}), ("/system/unwatch", {})):
            self.assertEqual(self.call("POST", path, body)[0], 400, path)
        self.assertEqual(self.call("POST", "/search", {"question": "x"}, Origin="https://evil.example")[0], 403)
        self.assertEqual(self.call("POST", "/system/watch", {"source": "news", "query": "abc", "hours": 24})[0], 200)
        watch = self.call("GET", "/system/data")[1]["watches"][0]
        self.assertEqual(self.call("POST", "/system/unwatch", {"id": watch["id"]})[0], 200)


class Upgrade(Base):
    def test_last_version_keeps_its_facts(self):
        path = self.folder / "old.db"
        con = sqlite3.connect(path)
        con.executescript(SCHEMA + MIGRATIONS[0] + "pragma user_version=1;")
        con.execute("insert into knowledge(claim, quote, document) values('solar panel fact','q','d')"); con.commit(); con.close()
        self.assertEqual([(r["claim"], r["url"], r["expires"]) for r in Store(path).recall("solar panel fact")], [("solar panel fact", "", 0)])
        self.assertTrue((self.folder / "system-before-2.db").is_file())


if __name__ == "__main__": unittest.main()
