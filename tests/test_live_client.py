import json, os, socket, tempfile, threading, unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock
from intelliresearch import demo
from intelliresearch.__main__ import main
from intelliresearch.llm import _connect_ipv4_first

ROLES = {"You plan": "planner", "You extract": "reader", "You correct": "repairer", "You are a skeptical": "skeptic", "Write a concise": "writer"}


class Handler(BaseHTTPRequestHandler):
    calls, auth = 0, set()
    def log_message(self, *a): pass
    def do_POST(self):
        Handler.calls += 1
        Handler.auth.add(self.headers.get("Authorization"))
        prompt = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["messages"][0]["content"]
        if Handler.calls == 1:          # first call is rate limited: the client must retry
            self.send_response(429); self.end_headers(); return
        role = next(r for start, r in ROLES.items() if prompt.startswith(start))
        text = "```json\n" + json.dumps(demo.ScriptedLLM().ask(role, prompt)) + "\n```"
        body = json.dumps({"choices": [{"message": {"content": text}}], "usage": {"total_tokens": 10}}).encode()
        self.send_response(200); self.end_headers(); self.wfile.write(body)


class LiveClient(unittest.TestCase):
    def test_ipv4_is_tried_first_and_ipv6_is_the_backup(self):
        v6, v4 = (socket.AF_INET6, 1, 6, "", ("::1", 1)), (socket.AF_INET, 1, 6, "", ("127.0.0.1", 1))
        for fail, tried in ((False, [v4[0]]), (True, [v4[0], v6[0]])):
            made = []
            def new(family, *_):
                made.append(family)
                return mock.Mock(connect=mock.Mock(side_effect=OSError("no") if fail and family == v4[0] else None))
            with mock.patch("socket.getaddrinfo", return_value=[v6, v4]), mock.patch("socket.socket", side_effect=new):
                _connect_ipv4_first(("x", 1), 5)
            self.assertEqual(made, tried)

    def test_research_command_over_http(self):
        server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        env = {"IR_BASE_URL": f"http://127.0.0.1:{server.server_port}/v1", "IR_MODEL": "m", "GEMINI_API_KEY": "secret"}
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, env), mock.patch("time.sleep"):
            for i, (name, text) in enumerate(demo.SOURCES.items()):   # prefix keeps the scripted order
                (Path(d) / f"{i}-{name}").write_text(text, encoding="utf-8")
            code = main(["research", demo.QUESTION, "--sources", d, "--out", d + "/out"])
            board = json.loads((Path(d) / "out/blackboard.json").read_text(encoding="utf-8"))
        server.shutdown(); server.server_close()
        self.assertEqual(code, 0)
        self.assertEqual(sum(e["verified"] is True for e in board["entries"]), 3)
        self.assertEqual(Handler.auth, {None})   # the Gemini key never goes to a custom server

    def test_missing_model_is_a_clear_error(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, clear=False):
            for k in ("IR_BASE_URL", "GEMINI_API_KEY"): os.environ.pop(k, None)
            (Path(d) / "a.txt").write_text("text", encoding="utf-8")
            self.assertEqual(main(["research", "q", "--sources", d]), 1)
