"""Claude's own message format, against a pretend server. No key and no cost."""
import json, os, tempfile, threading, unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock
from intelliresearch import demo, providers
from intelliresearch.agents import Metered
from intelliresearch.app import App
from intelliresearch.llm import ChatLLM, ClaudeLLM, LLMError
from intelliresearch.store import Store


def answer(text, stop="end_turn"):
    return 200, {"stop_reason": stop, "content": [{"type": "thinking", "thinking": ""}, {"type": "text", "text": text}], "usage": {"input_tokens": 7, "output_tokens": 3}}


def refused(code, text): return code, {"type": "error", "error": {"type": "x", "message": text}}


class Claude(unittest.TestCase):
    def setUp(self):
        self.seen, self.replies = [], []
        outer = self

        class Server(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def send(self, code, data):
                self.send_response(code); self.end_headers(); self.wfile.write(json.dumps(data).encode())
            def do_GET(self):
                outer.seen.append((self.path, {k.lower(): v for k, v in self.headers.items()}, None)); self.send(200, {"data": [{"id": "claude-opus-5-6"}]})
            def do_POST(self):
                outer.seen.append((self.path, {k.lower(): v for k, v in self.headers.items()}, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                self.send(*outer.replies.pop(0))
        server = HTTPServer(("127.0.0.1", 0), Server)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close); self.addCleanup(server.shutdown)
        address = ("Anthropic Claude", f"http://127.0.0.1:{server.server_port}/v1", "ANTHROPIC_API_KEY")
        for patch in (mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "claude-key", "GEMINI_API_KEY": "gemini-key", "IR_BASE_URL": ""}),
                      mock.patch.dict(providers.PROVIDERS, {"anthropic": address}), mock.patch("time.sleep")):
            patch.start(); self.addCleanup(patch.stop)
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        self.folder, self.llm = Path(folder.name), providers.client("anthropic:claude-opus-5-6")

    def test_request_and_reply(self):
        self.replies = [refused(529, "Overloaded"), answer('```json\n{"a": 1}\n```')]
        self.assertEqual(self.llm.ask("x", "Hello"), {"a": 1})
        path, headers, body = self.seen[-1]
        self.assertEqual((path, headers["x-api-key"], headers["anthropic-version"]), ("/v1/messages", "claude-key", "2026-10-21"))
        self.assertNotIn("authorization", headers); self.assertNotIn("gemini-key", str(self.seen))
        self.assertEqual((body["model"], body["messages"], body["output_config"]), ("claude-opus-5-6", [{"role": "user", "content": "Hello"}], {"effort": "medium"}))
        self.assertFalse({"temperature", "response_format"} & set(body))   # new Claude models refuse these
        self.assertEqual((self.llm.tokens, self.llm.list_models()), (10, ["claude-opus-5-6"]))

    def test_problems_are_explained(self):
        for reply, words in ((answer("", "refusal"), "declined"), (answer("{", "max_tokens"), "too long"), (refused(401, "invalid x-api-key"), "did not accept your key"),
                             (refused(400, "Your credit balance is too low"), "no credit left")):
            self.replies = [reply]
            with self.assertRaisesRegex(LLMError, words): self.llm.ask("x", "Hello")

    def test_a_refused_option_is_left_out(self):
        self.replies = [refused(400, "This model does not support the effort parameter."), answer("{}")]
        self.llm.ask("x", "Hello"); self.assertNotIn("output_config", self.seen[-1][2])

    def test_picture(self):
        self.replies = [answer("{}")]
        self.llm._complete([{"type": "text", "text": "Read"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,QUJD"}}])
        self.assertEqual(self.seen[-1][2]["messages"][0]["content"][1], {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "QUJD"}})

    def test_the_choice_is_used_and_a_gemini_model_never_goes_to_claude(self):
        app = App(self.folder, demo.ScriptedLLM)
        self.addCleanup(app.files.pool.shutdown)
        self.assertIsInstance(app.llm(), demo.ScriptedLLM)
        app.admin("ai", {"model": "anthropic:claude-haiku-5-5"})
        self.assertIsInstance(app.llm(), ClaudeLLM)
        self.assertGreaterEqual(app.quick_llm().timeout, 120)
        for bad in ("anthropic:other", None, ["x"]):
            with self.assertRaises(ValueError): app.admin("ai", {"model": bad})
        store = Store(self.folder / "other.db")
        store.new_version("reader", "", "gemini-3.5-flash-lite", "test")
        self.replies = [answer('{"claims": []}')]
        Metered(self.llm, store, "r").ask("reader", "Hello")
        self.assertEqual(self.seen[-1][2]["model"], "claude-opus-5-6")
        store.set("backup_model", "gemini-3.5-flash-lite"); self.replies = [refused(401, "no")]
        with mock.patch.object(ChatLLM, "ask", autospec=True, side_effect=[LLMError("HTTP 401"), {"claims": []}]) as ask:
            Metered(self.llm, store, "r").ask("reader", "Hello")
        backup = ask.call_args_list[-1].args[0]
        self.assertEqual((type(backup), backup.model, backup.api_key), (ChatLLM, "gemini-3.5-flash-lite", "gemini-key"))

    def test_missing_key(self):
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": ""}):
            self.assertEqual([c["missing"] for c in providers.choices()], [""] + ["ANTHROPIC_API_KEY"] * 3)
            app = App(self.folder / "b", demo.ScriptedLLM); self.addCleanup(app.files.pool.shutdown)
            with self.assertRaisesRegex(ValueError, "ANTHROPIC_API_KEY"): app.admin("ai", {"model": "anthropic:claude-opus-5-6"})


    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_the_key_is_kept_in_the_windows_settings_of_this_person(self):
        import winreg
        from intelliresearch.app import save_key
        with mock.patch("winreg.OpenKey") as place, mock.patch("winreg.SetValueEx") as write, mock.patch("winreg.DeleteValue", side_effect=FileNotFoundError) as remove:
            save_key("ANTHROPIC_API_KEY", "new"); self.assertEqual(os.environ["ANTHROPIC_API_KEY"], "new")
            save_key("ANTHROPIC_API_KEY", ""); self.assertNotIn("ANTHROPIC_API_KEY", os.environ)
        self.assertEqual(place.call_args.args[:2], (winreg.HKEY_CURRENT_USER, "Environment"))
        self.assertEqual((write.call_args.args[1:], remove.call_count), (("ANTHROPIC_API_KEY", 0, winreg.REG_SZ, "new"), 1))

    def test_connect_needs_a_working_connection(self):
        app = App(self.folder / "c", demo.ScriptedLLM); self.addCleanup(app.files.pool.shutdown)
        with mock.patch("intelliresearch.app.save_key") as save:
            for bad in (None, 5, "", "a b" * 20, "x" * 400, "key\r\nHost: other-" + "x" * 20):
                with self.assertRaises(ValueError): app.admin("connect", {"key": bad})
            with mock.patch.object(ClaudeLLM, "list_models", side_effect=LLMError("timed out")), self.assertRaisesRegex(ValueError, "not saved"):
                app.admin("connect", {"key": "k" * 40})
            save.assert_not_called()
            app.admin("connect", {"key": " " + "k" * 40 + " "}); save.assert_called_once_with("ANTHROPIC_API_KEY", "k" * 40)
        self.assertEqual(self.seen[-1][1]["x-api-key"], "k" * 40)   # the key was tried before it was kept


if __name__ == "__main__":
    unittest.main()
