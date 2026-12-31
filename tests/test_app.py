import http.client, json, sys, tempfile, threading, time, unittest
from email.message import Message
from io import BytesIO
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).parents[1] / "src"))
from intelliresearch import app as app_module, demo, sources
from intelliresearch.app import App, make_server, read_request
from intelliresearch.llm import LLMError

FILES = [{"name": n, "text": t} for n, t in demo.SOURCES.items()]


class Slow(demo.ScriptedLLM):
    def __init__(self): self.go = threading.Event()
    def ask(self, role, prompt):
        self.go.wait(5)
        return super().ask(role, prompt)


class Broken:
    def ask(self, role, prompt): raise LLMError("HTTP 500")


class LocalApp(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.app = App(Path(folder.name), demo.ScriptedLLM)
        self.server = make_server(self.app, 0)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def call(self, method, path, body=None, **headers):
        c = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        base = {"Content-Type": "application/json"} if method == "POST" else {}
        c.request(method, path, None if body is None else json.dumps(body), {**base, **headers})
        r = c.getresponse()
        text = r.read().decode()
        c.close()
        return r.status, json.loads(text) if r.getheader("Content-Type").startswith("application/json") else text

    def finish(self):
        for _ in range(200):
            status = self.call("GET", "/status")[1]
            if status["state"] != "running": return status
            time.sleep(0.02)
        self.fail("The job did not finish.")

    def test_question_and_files_become_a_saved_report(self):
        self.assertIn("Your question", self.call("GET", "/")[1])
        self.assertEqual(self.call("POST", "/research", {"question": demo.QUESTION, "files": FILES})[0], 202)
        job = self.finish()
        self.assertEqual((job["state"], job["passed"], job["rejected"], job["removed"]), ("done", 3, 3, 1))
        self.assertIn("Rejected before publication", self.call("GET", f"/report/{job['report']}")[1])
        self.assertTrue((Path(job["folder"]) / "report.html").is_file())

    def test_other_websites_are_refused(self):
        self.assertEqual(self.call("GET", "/status", Host="evil.example")[0], 403)
        self.assertEqual(self.call("POST", "/demo", {}, Origin="https://evil.example")[0], 403)
        self.assertEqual(self.call("POST", "/demo", {}, **{"Content-Type": "text/plain"})[0], 403)
        self.assertEqual(self.app.job["state"], "idle")

    def test_only_known_reports_are_served(self):
        for path in ("/report/none", "/report/../../LICENSE", "/LICENSE"):
            self.assertEqual(self.call("GET", path)[0], 404, path)

    def test_second_app_on_the_same_port_is_refused(self):
        with self.assertRaises(OSError): make_server(self.app, self.server.server_port)

    def test_too_large_is_refused(self):
        self.assertEqual(self.call("POST", "/research", **{"Content-Length": str(app_module.MAX_BODY + 1)})[0], 413)

    def test_one_job_at_a_time(self):
        slow = Slow()
        self.app.make_llm = lambda: slow
        body = {"question": "Q?", "files": FILES}
        self.assertEqual(self.call("POST", "/research", body)[0], 202)
        self.assertEqual(self.call("POST", "/research", body)[0], 409)
        slow.go.set()
        self.assertEqual(self.finish()["state"], "done")

    def test_saved_reports_can_be_opened_again(self):
        self.call("POST", "/demo", {})
        job = self.finish()
        later = App(self.app.out, demo.ScriptedLLM)
        self.assertEqual([(r["id"], r["question"]) for r in later.saved()], [(job["report"], demo.QUESTION)])
        self.assertIn("Rejected before publication", later.report(job["report"]))
        self.assertIsNone(later.report("missing"))

    def test_private_links_are_refused(self):
        for url in ("http://127.0.0.1/", "http://localhost:8765/", "http://192.168.1.1/", "http://[::1]/", "file:///C:/x", "x", ""):
            code, reply = self.call("POST", "/fetch", {"url": url})
            self.assertEqual((code, "error" in reply), (400, True), url)

    def test_web_page_becomes_a_document(self):
        class Page(BytesIO):
            url, headers = "https://example.com/a%20b/", Message()
        Page.headers["Content-Type"] = "text/html; charset=utf-8"
        opener = mock.Mock(open=lambda *a, **k: Page("<title>T</title><p>Café</p>".encode()))
        with mock.patch.object(sources, "_check_public"), mock.patch("urllib.request.build_opener", return_value=opener):
            name, text = sources.fetch("https://example.com/a%20b/")
        self.assertEqual((name, text.split()), ("example.com/a b", ["T", "Café"]))
        self.assertEqual(read_request({"question": "Q", "files": [{"name": name, "text": text, "web": True}]})[1], {name: text})

    def test_topic_becomes_a_document(self):
        def wiki(pages):
            return mock.patch.object(sources._OPENER, "open", lambda *a, **k: BytesIO(json.dumps({"query": {"pages": pages}}).encode()))
        with wiki([{"title": "Tea", "extract": "Tea is a drink.\n== References ==\nBook"}]):
            self.assertEqual(self.call("POST", "/topic", {"topic": "tea"}),
                             (200, {"name": "Wikipedia: Tea", "text": "Tea is a drink.", "shortened": False}))
        with wiki([{"title": "Tea", "extract": "Tea is a drink.\n" * 9000}]):
            _, text, shortened = sources.look_up("tea")
            self.assertTrue(shortened and len(text) <= sources.MAX_ARTICLE and text.endswith("drink."))
        with wiki([]):
            self.assertEqual(self.call("POST", "/topic", {"topic": "zzqx"})[0], 400)
        for bad in ("", "x" * 201, 5, None):
            self.assertEqual(self.call("POST", "/topic", {"topic": bad})[0], 400)
        with mock.patch.object(sources._OPENER, "open", side_effect=OSError), self.assertRaisesRegex(ValueError, "could not be reached"):
            sources.look_up("tea")

    def test_detailed_quick_answer(self):
        prompts = []
        self.app.make_llm = lambda: mock.Mock(ask=lambda role, prompt: prompts.append(prompt) or {"answer": "Yes.", "example": " Tea. ", "limits": 5})
        self.assertEqual([self.call("POST", "/quick", {"question": "Q?", "detailed": d})[1]["answer"] for d in (False, True)],
                         ["Yes.", "Yes.\n\nTea."])
        self.assertIn("at most 150 words", prompts[0])
        self.assertIn("four parts", prompts[1])

    def test_redirect_to_a_private_address_is_refused(self):
        with self.assertRaises(ValueError):
            sources._Redirects().redirect_request(None, None, 302, "", {}, "http://127.0.0.1/")

    def test_pdf_text_and_missing_package(self):
        page = mock.Mock(extract_text=lambda: "Hello from a PDF")
        item = {"question": "Q", "files": [{"name": "a.pdf", "text": "eHg="}]}
        with mock.patch.dict("sys.modules", pypdf=mock.Mock(PdfReader=lambda f: mock.Mock(pages=[page]))):
            self.assertEqual(read_request(item)[1], {"a.pdf": "Hello from a PDF"})
        with mock.patch.dict("sys.modules", pypdf=None), self.assertRaisesRegex(ValueError, "pip install pypdf"):
            read_request(item)

    def test_quick_answer(self):
        self.app.make_llm = lambda: mock.Mock(ask=lambda role, prompt: {"answer": " Yes. "})
        self.assertEqual(self.call("POST", "/quick", {"question": "Q?"}), (200, {"answer": "Yes."}))
        self.assertEqual(self.call("POST", "/quick", {"question": " "})[0], 400)
        self.app.make_llm = lambda: mock.Mock(ask=lambda role, prompt: {})
        self.assertEqual(self.call("POST", "/quick", {"question": "Q?"})[0], 400)

    def test_follow_up_uses_only_checked_claims(self):
        self.call("POST", "/demo", {})
        report = self.finish()["report"]
        prompts = []
        def ask(role, prompt):
            prompts.append(prompt)
            return {"sections": [{"heading": "H", "sentences": [
                {"text": "Revenue was $48.2 million.", "cites": ["e1"]}, {"text": "It employed 330 people.", "cites": ["e3"]},
                {"text": "Revenue was $99 million.", "cites": ["e1"]}]}]}
        self.app.make_llm = lambda: mock.Mock(ask=ask)
        code, reply = self.call("POST", "/followup", {"report": report, "question": "How much revenue?"})
        self.assertEqual((code, reply), (200, {"sentences": [{"text": "Revenue was $48.2 million.", "cites": ["e1"]}], "removed": 2}))
        self.assertIn("How much revenue?", prompts[0])
        self.assertNotIn("330", prompts[0])   # a rejected claim never reaches the writer
        for bad in ("missing", "../x", None):
            self.assertEqual(self.call("POST", "/followup", {"report": bad, "question": "Q?"})[0], 400)

    def test_role_reaches_the_planner_and_writer_but_not_the_checks(self):
        roles = self.call("GET", "/roles")[1]["roles"]
        self.assertEqual([r["id"] for r in roles], ["analyst", "marketer", "pm", "creator", "researcher"])
        self.assertTrue(all(r["label"] and len(r["questions"]) == 3 for r in roles))
        seen, counts = {}, []
        class Spy(demo.ScriptedLLM):
            def ask(self, role, prompt):
                seen.setdefault(role, []).append(prompt)
                return super().ask(role, prompt)
        self.app.make_llm = Spy
        for role in ("", "marketer"):
            seen.clear()
            self.assertEqual(self.call("POST", "/research", {"question": demo.QUESTION, "files": FILES, "role": role})[0], 202)
            job = self.finish()
            counts.append((job["passed"], job["rejected"], job["removed"]))
            for step, prompts in seen.items():
                told = any("Reader: marketer" in p for p in prompts)
                self.assertEqual(told, bool(role) and step in ("planner", "writer"), step)
                self.assertEqual(any("Limits to mention" in p for p in prompts), bool(role) and step == "writer", step)
            self.assertEqual("Written for: Marketer." in self.call("GET", f"/report/{job['report']}")[1], bool(role))
        self.assertEqual(counts[0], counts[1])
        self.call("POST", "/followup", {"report": job["report"], "question": "Q?", "role": "pm"})
        self.assertIn("Reader: product manager", seen["writer"][-1])

    def test_unknown_role_is_refused(self):
        for bad in ("boss", 5, ["pm"]):
            self.assertEqual(self.call("POST", "/research", {"question": "Q?", "files": FILES, "role": bad})[0], 400)
        self.assertEqual(self.app.job["state"], "idle")

    def test_failures_are_explained(self):
        self.app.make_llm = Broken
        self.call("POST", "/research", {"question": "Q?", "files": FILES})
        job = self.finish()
        self.assertEqual((job["state"], job["error"]), ("failed", "HTTP 500"))

    def test_missing_key_is_reported(self):
        def no_key(): raise LLMError("No model is configured.")
        self.app.make_llm = no_key
        self.assertFalse(self.call("GET", "/status")[1]["ready"])
        self.assertEqual(self.call("POST", "/research", {"question": "Q?", "files": FILES})[0], 400)

    def test_bad_input_is_explained(self):
        good = {"name": "a.txt", "text": "Hello"}
        for data in ([], {}, {"question": " ", "files": [good]}, {"question": "Q", "files": []},
                     {"question": "Q", "files": [good, good]}, {"question": "Q" * 1001, "files": [good]},
                     {"question": "Q", "files": [{"name": "a.pdf", "text": "x"}]}, {"question": "Q", "files": [{"name": "a.exe", "text": "x"}]},
                     {"question": "Q", "files": [{"name": "a.txt", "text": " "}]}, {"question": "Q", "files": [1]}):
            with self.assertRaises(ValueError): read_request(data)
        self.assertEqual(read_request({"question": "Q", "files": [{"name": "a.html", "text": "<p>Hi</p><script>x</script>"}]})[1]
                         ["a.html"].strip(), "Hi")
