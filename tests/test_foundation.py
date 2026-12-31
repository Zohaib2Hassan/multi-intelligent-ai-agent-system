import http.client, json, os, shutil, sqlite3, sys, tempfile, threading, unittest
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).parents[1] / "src"))
from intelliresearch import improve, providers
from intelliresearch.agents import Metered, on_duty, set_paused, specialists
from intelliresearch.broker import Broker
from intelliresearch.llm import ChatLLM, LLMError
from intelliresearch.store import MIGRATIONS, SCHEMA, Store
from intelliresearch.team import ask_team
import test_app


class Folder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.store = Store(self.folder / "system.db")

    def types(self): return [r["type"] for r in self.store.rows("select type from events order by id")]


class Messages(Folder):
    def send(self, key="k", **more): return Broker(self.store).send("t", "coordinator", "sp-data", "task", "Do it", key, **more)
    def row(self, message): return self.store.rows("select * from messages where id=?", message)[0]

    def test_same_key_is_sent_and_handled_once(self):
        first, broker, handled = self.send(), Broker(self.store), []
        self.assertEqual(self.send(), first)
        def handler(m): handled.append(m["text"]); return "ok"
        self.assertEqual(broker.deliver([first], handler), {first: "ok"})
        self.assertIsInstance(broker.deliver([first], handler)[first], LLMError)
        self.assertEqual((handled, self.row(first)["status"], self.row(first)["attempts"]), (["Do it"], "done", 1))

    def test_many_workers_never_share_a_message(self):
        m, handled = self.send(), []
        with ThreadPoolExecutor(8) as pool:
            list(pool.map(lambda _: Broker(self.store).deliver([m], lambda x: handled.append(1) or "ok"), range(8)))
        self.assertEqual(len(handled), 1)

    def test_retry_then_dead(self):
        for errors, status, attempts in ((["bad JSON"], "done", 2), (["bad JSON"] * 3, "dead", 2), (["busy (HTTP 503)"] * 3, "dead", 1)):
            left, m = list(errors), self.send(str(errors))
            def handler(_):
                if left: raise LLMError(left.pop())
                return "ok"
            Broker(self.store).deliver([m], handler)
            self.assertEqual((self.row(m)["status"], self.row(m)["attempts"]), (status, attempts), errors)
        self.assertEqual(self.types().count("TASK_FAILED"), 2)

    def test_a_bug_does_not_leave_work_open(self):
        m = self.send()
        with self.assertRaises(ZeroDivisionError): Broker(self.store).deliver([m], lambda _: 1 / 0)
        self.assertEqual(self.row(m)["status"], "dead")

    def test_urgent_first_and_bad_messages_refused(self):
        ids, order = [self.send("a"), self.send("b", priority=1)], []
        Broker(self.store).deliver(ids, lambda m: order.append(m["key"]) or 1, workers=1)
        self.assertEqual(order, ["b", "a"])
        with self.assertRaises(ValueError): self.send("c", priority=0)
        with self.assertRaises(ValueError): Broker(self.store).send("t", "a", "b", "gossip", "x", "k2")

    def test_work_left_by_a_crash_is_closed(self):
        m = self.send()
        self.assertEqual((Broker(self.store).recover(), self.row(m)["status"], Broker(self.store).recover()), (1, "dead", 0))


class Data(Folder):
    def test_older_file_is_copied_and_upgraded(self):
        path = self.folder / "old.db"
        con = sqlite3.connect(path)
        con.executescript(SCHEMA)
        con.execute("insert into messages(run, sender, receiver, kind, text, at) values('r','a','b','task','kept',1)")
        con.commit(); con.close()
        old = Store(path)
        self.assertEqual(old.rows("select text, status, priority from messages"), [{"text": "kept", "status": "done", "priority": 5}])
        self.assertTrue((self.folder / f"system-before-{len(MIGRATIONS)}.db").is_file())
        self.assertEqual(Store(path).rows("pragma user_version")[0]["user_version"], len(MIGRATIONS))   # opening again changes nothing

    def test_file_from_a_newer_app_is_refused(self):
        self.store.event("x")
        con = sqlite3.connect(self.store.path); con.execute("pragma user_version=99"); con.close()
        with self.assertRaisesRegex(ValueError, "newer version"): Store(self.store.path).rows("select 1")

    def test_many_threads_can_open_a_new_file(self):
        store = Store(self.folder / "new.db")
        with ThreadPoolExecutor(8) as pool: list(pool.map(lambda i: store.event(str(i)), range(24)))
        self.assertEqual(store.last_event(), 24)

    def test_listener_wakes_up_and_catches_up(self):
        self.store.event("one")
        threading.Timer(0.1, lambda: self.store.event("two", "TASK_CREATED")).start()
        self.assertEqual([e["text"] for e in self.store.events_after(1, wait=5)], ["two"])
        self.assertEqual([e["text"] for e in self.store.events_after(0)], ["one", "two"])


class Provider(BaseHTTPRequestHandler):
    """A pretend provider that refuses "temperature", or always fails."""
    fail, seen = False, []
    def log_message(self, *a): pass
    def send(self, code, body):
        self.send_response(code); self.end_headers(); self.wfile.write(json.dumps(body).encode())
    def do_GET(self): self.send(200, {"data": [{"id": "llama3:8b"}, {"id": "llama-embed"}]})
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Provider.seen.append((body["model"], self.headers.get("Authorization"), "temperature" in body))
        if Provider.fail: return self.send(401, {"error": "bad key"})
        if "temperature" in body: return self.send(400, {"error": "temperature is not supported"})
        self.send(200, {"choices": [{"message": {"content": '{"answer": "from llama"}'}}], "usage": {"total_tokens": 7}})


class Providers(Folder):
    def setUp(self):
        super().setUp()
        Provider.fail, Provider.seen = False, []
        server = HTTPServer(("127.0.0.1", 0), Provider)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close); self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_port}/v1"
        clean = {k: v for k, v in os.environ.items() if k not in {p[2] for p in providers.PROVIDERS.values()} | {"IR_BASE_URL"}}
        for patch in (mock.patch.dict(os.environ, clean | {"OLLAMA_ON": "1"}, clear=True),
                      mock.patch.dict(providers.PROVIDERS, {"ollama": ("Ollama", self.url, "OLLAMA_ON")})):
            patch.start(); self.addCleanup(patch.stop)

    def test_names(self):
        self.assertEqual([providers.split(m) for m in ("gemini-3", "openai:gpt-x", "ollama:llama3:8b", "llama3:8b")],
                         [("", "gemini-3"), ("openai", "gpt-x"), ("ollama", "llama3:8b"), ("", "llama3:8b")])
        with self.assertRaisesRegex(LLMError, "OPENAI_API_KEY"): providers.client("openai:gpt-x")

    def test_another_provider_is_listed_and_used(self):
        main = mock.Mock(list_models=lambda: ["main-1"])
        improve.check_models(main, self.store)
        self.assertEqual([r["id"] for r in self.store.rows("select id from models order by id")], ["main-1", "ollama:llama3:8b"])
        self.store.new_version("quick", "", "ollama:llama3:8b", "n")
        self.assertEqual(Metered(ChatLLM(self.url, "main", "SECRET"), self.store, "r").ask("quick", "Q"), {"answer": "from llama"})
        self.assertEqual(Provider.seen, [("llama3:8b", None, True), ("llama3:8b", None, False)])   # the main key is never sent to it
        self.assertEqual(self.store.rows("select model, tokens from calls"), [{"model": "llama3:8b", "tokens": 7}])

    def test_backup_is_used_only_when_chosen_and_only_for_provider_trouble(self):
        dead = ChatLLM("http://127.0.0.1:9/v1", "main")
        dead.tries = 1
        with self.assertRaises(LLMError): Metered(dead, self.store, "r").ask("quick", "Q")
        self.assertEqual(Provider.seen, [])
        self.store.set("backup_model", "ollama:llama3:8b")
        with mock.patch("time.sleep"):
            self.assertEqual(Metered(dead, self.store, "r").ask("quick", "Q"), {"answer": "from llama"})
            with self.assertRaises(LLMError): Metered(dead, self.store, "r", {}).ask("quick", "Q")   # a test must not switch models
        self.assertIn("SYSTEM_ALERT", self.types())
        other = mock.Mock(ask=mock.Mock(side_effect=LLMError("not valid JSON")))
        used = len(Provider.seen)
        with self.assertRaises(LLMError): Metered(other, self.store, "r").ask("quick", "Q")
        self.assertEqual(len(Provider.seen), used)


class Pausing(Folder):
    def test_paused_specialist_gets_no_work(self):
        set_paused(self.store, "sp-data", True)
        prompts, c = [], iter([{"team": [{"agent": "sp-data", "task": "T"}, {"agent": "sp-maths", "task": "T"}]}, {"answer": "A"}])
        def ask(role, prompt): prompts.append(prompt); return next(c) if role == "coordinator" else {"answer": role}
        self.assertEqual([m["name"] for m in ask_team("Q?", mock.Mock(ask=ask), self.store, "t")["team"]], ["Mathematics"])
        self.assertNotIn('"sp-data"', prompts[0])
        set_paused(self.store, "sp-data", False)
        self.assertIn("sp-data", on_duty(self.store))
        for agent in ("skeptic", "checker", None):
            with self.assertRaises(ValueError): set_paused(self.store, agent, True)
        people = list(specialists(self.store))
        for agent in people[1:]: set_paused(self.store, agent, True)
        with self.assertRaises(ValueError): set_paused(self.store, people[0], True)


class Live(test_app.LocalApp):
    """Runs every app test again, and these."""
    def test_live_events(self):
        self.assertEqual(self.call("GET", "/events", Host="evil.example")[0], 403)
        self.app.store.event("before")
        def listen(**headers):
            c = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
            self.addCleanup(c.close)
            c.request("GET", "/events", headers=headers)
            return c.getresponse()
        fresh, back = listen(), listen(**{"Last-Event-ID": "0"})
        def data(r):
            while not (line := r.readline()).startswith(b"data:"): pass
            return json.loads(line[5:])
        self.assertEqual((data(fresh), data(back), data(back)["text"]), ({}, {}, "before"))
        self.app.store.event("now", "TASK_CREATED")
        self.assertEqual((data(fresh)["type"], data(back)["text"]), ("TASK_CREATED", "now"))

    def test_health_and_new_actions(self):
        code, health = self.call("GET", "/health")
        self.assertEqual((code, health["ok"], health["dead"]), (200, True, 0))
        def no_key(): raise LLMError("No model")
        make, self.app.make_llm = self.app.make_llm, no_key
        self.assertEqual(self.call("GET", "/health")[0], 503)
        self.app.make_llm = make
        self.assertEqual(self.call("POST", "/system/pause", {"agent": "sp-data"})[0], 200)
        data = self.call("GET", "/system/data")[1]
        self.assertEqual([a["id"] for a in data["agents"] if a["paused"]], ["sp-data"])
        self.assertEqual(len(data["providers"]), 6)
        self.assertNotIn("SECRET", json.dumps(data))
        for action, body in (("pause", {"agent": "writer"}), ("backup-model", {"model": "made-up"}), ("backup-model", {})):
            self.assertEqual(self.call("POST", f"/system/{action}", body)[0], 400, action)
        self.assertEqual(self.call("POST", "/system/backup-model", {"model": ""})[0], 200)


if __name__ == "__main__": unittest.main()
