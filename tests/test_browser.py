"""The Files page in a real browser, with a scripted AI. Needs playwright and Chrome, otherwise it is skipped. No AI key."""
import sys, tempfile, threading, unittest
from pathlib import Path
sys.path[:0] = [str(Path(__file__).parents[1] / p) for p in ("src", "evals", "tests")]
import make_files as made
from intelliresearch import formats
from intelliresearch.app import App, make_server
from test_files import NOTICE, Model

try:
    from playwright.sync_api import expect, sync_playwright
except ImportError:
    sync_playwright = None

DROP = """files => { const d = new DataTransfer(); for (const [name, bytes] of files) d.items.add(new File([new Uint8Array(bytes)], name));
  for (const kind of ["dragover", "drop"]) document.querySelector("#drop").dispatchEvent(new DragEvent(kind, {bubbles: true, cancelable: true, dataTransfer: d})); }"""


@unittest.skipUnless(sync_playwright, "needs playwright")
class FilesPage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.play = sync_playwright().start()
        cls.addClassCleanup(cls.play.stop)
        try:
            cls.browser = cls.play.chromium.launch(channel="chrome")
        except Exception as exc:
            raise unittest.SkipTest("needs Chrome") from exc
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.app = App(Path(folder.name), lambda: Model({"sentences": [NOTICE]}))
        self.addCleanup(self.app.files.pool.shutdown)
        server = make_server(self.app, 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close); self.addCleanup(server.shutdown)
        self.page = self.browser.new_page()
        self.addCleanup(self.page.close)
        self.problems = []
        self.page.on("pageerror", lambda e: self.problems.append(str(e)))
        self.page.on("dialog", lambda d: d.accept())
        self.page.goto(f"http://127.0.0.1:{server.server_port}/files")
        expect(self.page.locator("#mine")).to_contain_text("No files yet")

    def drop(self, *names):
        self.page.evaluate(DROP, [[n, list(made.files()[n])] for n in names])
        for n in names:
            expect(self.row(n)).to_contain_text("part" if n.endswith(".md") else "", timeout=15000)

    def row(self, name):
        return self.page.locator("#mine li").filter(has=self.page.get_by_text(name, exact=True))

    def test_drop_ask_jump_and_delete(self):
        self.drop("contract.md", "offer.md")
        self.row("offer.md").get_by_role("checkbox").uncheck()
        self.page.fill("#question", "How long is the notice?")
        self.page.click("#go")
        expect(self.page.locator("#items")).to_contain_text(NOTICE["text"])
        self.page.locator("#items .cite").first.click()   # jumps to the place in the file
        mark = self.page.locator("#part-3 mark")
        expect(mark).to_have_text("end the agreement with 60 days written notice"); expect(mark).to_be_in_viewport()
        with self.page.expect_download() as got:
            self.page.select_option("#format", "docx"); self.page.click("#save")
        data = Path(got.value.path()).read_bytes()
        self.assertEqual(formats.result(data, "a.docx")["format"], "docx")
        self.row("contract.md").get_by_role("button", name="Delete").click()
        expect(self.row("contract.md")).to_have_count(0)
        for gone in ("#answer", "#viewer"): expect(self.page.locator(gone)).to_be_hidden()
        expect(self.page.locator("#old")).to_contain_text("No answers yet")
        self.assertFalse([p.name for p in self.app.files.folder.rglob("*") if p.is_file() and b"Northwind" in p.read_bytes()])
        expect(self.row("offer.md")).to_have_count(1)
        self.assertEqual(self.problems, [])

    def test_warnings_and_refusals(self):
        self.drop("bomb.zip", "locked.zip", "order.md")
        expect(self.row("bomb.zip")).to_contain_text("dangerous size", timeout=15000)
        expect(self.row("locked.zip")).to_contain_text("Locked with a password")
        expect(self.row("order.md")).to_contain_text("looks like orders for an AI")
        for bad in ("bomb.zip", "locked.zip"): expect(self.row(bad).get_by_role("checkbox")).to_be_disabled()
        self.page.click("#none")
        expect(self.page.locator("#go")).to_be_disabled()
        self.drop("order.md")   # the same content again
        expect(self.page.locator("#sending")).to_contain_text("already have a file with the same content")
        expect(self.page.locator("#mine li")).to_have_count(3)
        self.assertEqual(self.problems, [])

    def test_text_from_files_is_never_run(self):
        name, text = "x<img src=q onerror=window.hit=1>.md", "# <script>window.hit=1</script>\n<img src=q onerror=window.hit=1>\n"
        self.page.evaluate(DROP, [[name, list(text.encode())]])
        opener = self.page.locator("#mine").get_by_role("button", name="Open")
        opener.click(timeout=15000)
        expect(self.page.locator("#parts")).to_contain_text("<img src=q")
        self.assertIsNone(self.page.evaluate("window.hit ?? null")); self.assertEqual(self.page.locator("main img, main script").count(), 0)

    def test_phone_and_keyboard(self):
        self.page.set_viewport_size({"width": 375, "height": 800})
        self.drop("contract.md")
        self.assertLessEqual(self.page.evaluate("document.documentElement.scrollWidth"), 375)
        self.page.focus("#question"); self.page.keyboard.type("Notice?"); self.page.keyboard.press("Tab"); self.page.keyboard.press("Enter")
        expect(self.page.locator("#items")).to_contain_text("60 days")


if __name__ == "__main__":
    unittest.main()
