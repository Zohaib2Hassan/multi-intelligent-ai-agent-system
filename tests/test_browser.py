"""The pages in a real browser, with a scripted AI. Needs playwright and Chrome, otherwise it is skipped. No AI key."""
import io, os, sys, tempfile, threading, unittest
from unittest import mock
from pathlib import Path
sys.path[:0] = [str(Path(__file__).parents[1] / p) for p in ("src", "evals", "tests")]
import make_files as made
from intelliresearch import demo, formats, providers
from intelliresearch.llm import LLMError
from intelliresearch.app import App, make_server
from test_files import NOTICE, Model

try:
    from playwright.sync_api import expect, sync_playwright
except ImportError:
    sync_playwright = None

DROP = """files => { const d = new DataTransfer(); for (const [name, bytes] of files) d.items.add(new File([new Uint8Array(bytes)], name));
  for (const kind of ["dragover", "drop"]) document.querySelector("#drop").dispatchEvent(new DragEvent(kind, {bubbles: true, cancelable: true, dataTransfer: d})); }"""


@unittest.skipUnless(sync_playwright, "needs playwright")
class Page(unittest.TestCase):
    path, llm = "/", demo.ScriptedLLM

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
        self.app = App(Path(folder.name), self.llm)
        self.addCleanup(self.app.files.pool.shutdown)
        server = make_server(self.app, 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close); self.addCleanup(server.shutdown)
        self.page = self.browser.new_page()
        self.addCleanup(self.page.close)
        self.problems = []
        self.page.on("pageerror", lambda e: self.problems.append(str(e)))
        self.page.on("dialog", lambda d: d.accept())
        self.address = f"http://127.0.0.1:{server.server_port}/"
        self.page.goto(self.address + self.path[1:])


class AskPage(Page):
    def add(self, *files):
        self.page.evaluate(DROP.replace("#drop", "#composer"), [[n, list(t.encode())] for n, t in files])

    def test_documents_to_a_report_and_back(self):
        page = self.page
        expect(page.get_by_label("Gemini")).to_be_checked()
        self.add(*demo.SOURCES.items())
        expect(page.locator("#files li")).to_have_count(len(demo.SOURCES))
        expect(page.get_by_label("Documents", exact=True)).to_be_checked()   # chosen by itself
        page.click("#attach"); expect(page.locator("#drop")).to_be_visible()
        page.fill("#question", demo.QUESTION); page.press("#question", "Enter")
        expect(page.locator("#result")).to_be_visible(timeout=15000)
        expect(page.locator("#drop")).to_be_hidden()   # it would cover the report
        expect(page.locator("#numbers")).to_contain_text("3 claims passed, 3 rejected")
        expect(page.locator("#thread")).to_have_text(demo.QUESTION); expect(page.locator("#welcome")).to_be_hidden()
        expect(page.locator("#savedlist button")).to_have_count(1)
        page.click("#new")
        expect(page.locator("#welcome")).to_be_visible(); expect(page.locator("#result")).to_be_hidden()
        expect(page.locator("#files li")).to_have_count(0); expect(page.get_by_label("Search", exact=True)).to_be_checked()
        page.fill("#find", "zzz"); expect(page.locator("#savedlist li")).to_be_hidden()
        page.fill("#find", demo.QUESTION[:9].upper()); page.locator("#savedlist button").click()
        expect(page.locator("#result")).to_be_visible(); expect(page.locator("#savedlist [aria-current]")).to_have_count(1)
        self.assertEqual(self.problems, [])

    def test_each_kind_of_answer_calls_its_own_service(self):
        called = []
        self.page.route("**/*", lambda r: (called.append((r.request.url.rsplit("/", 1)[1], r.request.post_data_json)), r.fulfill(status=400, json={"error": "stop"})) if r.request.method == "POST" else r.continue_())
        self.page.select_option("#role", "analyst")
        for name, path in (("Search", "search"), ("Quick", "quick"), ("Team", "team")):
            self.page.get_by_text(name, exact=True).and_(self.page.locator("#modes label")).click()
            self.page.fill("#question", f"Q {name}"); self.page.click("#send")
            expect(self.page.locator("#message")).to_have_text("stop"); expect(self.page.locator("#send")).to_be_enabled()
            self.assertEqual((called[-1][0], called[-1][1]["question"]), (path, f"Q {name}"))
        self.assertEqual((len(called), called[0][1]["role"]), (3, "analyst"))

    def test_choosing_an_ai(self):
        page = self.page
        click = lambda name: page.locator("#aibox .picks label", has_text=name).click()
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "", "IR_BASE_URL": ""}):
            page.reload(); expect(page.locator("#ai option")).to_have_count(4)
            click("Claude")
            expect(page.locator("#connect")).to_be_visible(); page.click("#keyclose")
            expect(page.get_by_label("Gemini")).to_be_checked(); expect(page.locator("#ai")).to_be_hidden()
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test", "IR_BASE_URL": ""}):
            click("Claude")
            expect(page.locator("#goes")).to_contain_text("Anthropic charges"); expect(page.locator("#message")).to_be_empty()
            expect(page.locator("#ai option")).to_have_text(["Opus 5.6", "Sonnet 5.6", "Haiku 5.5", "Change key"])
            page.select_option("#ai", "anthropic:claude-sonnet-5-6"); expect(page.locator("#ai")).to_be_enabled()
            for path in ("files", "system"):   # the same on every page
                page.goto(page.url.rsplit("/", 1)[0] + "/" + path)
                expect(page.locator("#ai")).to_have_value("anthropic:claude-sonnet-5-6"); expect(page.locator("#aibox")).to_be_visible()
            self.assertEqual(self.app.llm().model, "claude-sonnet-5-6")
            click("Gemini"); expect(page.locator("#ai")).to_be_hidden()
        self.assertEqual(self.app.store.setting("ai_model", "x"), ""); self.assertEqual(self.problems, [])

    def test_connecting_claude_once(self):
        page, kept, secret = self.page, {}, "sk-ant-pretend-key-0123456789"
        keep = lambda name, value: (kept.update({name: value}), os.environ.update({name: value}))
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "", "IR_BASE_URL": ""}), mock.patch("intelliresearch.app.save_key", keep), \
                mock.patch("intelliresearch.llm.ClaudeLLM.list_models", side_effect=[LLMError("HTTP Error 401: Unauthorized"), ["m"]]):
            page.reload(); page.locator("#aibox .picks label", has_text="Claude").click()
            expect(page.locator("#connect")).to_be_visible(); self.assertEqual(page.get_attribute("#key", "type"), "password")
            page.fill("#key", "short"); page.click("#keysave"); expect(page.locator("#keynote")).to_contain_text("does not look like a key")
            page.fill("#key", secret); page.click("#keysave"); expect(page.locator("#keynote")).to_contain_text("did not accept"); self.assertEqual(kept, {})
            page.click("#keysave"); expect(page.locator("#message")).to_contain_text("Claude is connected"); expect(page.locator("#connect")).to_be_hidden()
            self.assertEqual(kept, {"ANTHROPIC_API_KEY": secret}); expect(page.get_by_role("radio", name="Claude")).to_be_checked()
            self.assertEqual(self.app.llm().model, "claude-opus-5-6")
            self.assertEqual(page.input_value("#key"), ""); self.assertNotIn(secret, page.content())
            self.assertNotIn(secret, page.evaluate("Promise.all(['/status', '/system/data'].map(u => fetch(u).then(r => r.text()))).then(t => t.join())"))
            page.goto(page.url + "files"); page.select_option("#ai", "key"); page.click("#keyremove")   # the same box on every page
            expect(page.locator("#message")).to_contain_text("removed"); expect(page.get_by_role("radio", name="Gemini")).to_be_checked()
            self.assertEqual(kept, {"ANTHROPIC_API_KEY": ""}); self.assertEqual(self.app.store.setting("ai_model", ""), "")
        self.problems = [p for p in self.problems if "400" not in p]; self.assertEqual(self.problems, [])

    def test_irys_and_google_open_their_own_site(self):
        page, pages = self.page, self.page.context
        pages.grant_permissions(["clipboard-read", "clipboard-write"])
        for site in ("https://core.iqidis.ai/**", "https://www.google.com/**"):
            pages.route(site, lambda route: route.fulfill(body="stand-in"))   # never the real site
        click = lambda name: page.locator("#aibox .picks label", has_text=name).click()
        question = "Is 5% & more allowed?"
        for name, address in (("Irys", "https://core.iqidis.ai/"), ("Google", "https://www.google.com/search?q=Is%205%25%20%26%20more%20allowed%3F")):
            click(name); expect(page.locator("#hint")).to_contain_text(f"Opens {name}"); expect(page.locator("#modes")).to_be_hidden()
            expect(page.locator("#goes")).to_have_text(f"Your question goes to {name} when you ask there")
            page.fill("#question", ""); page.click("#send"); expect(page.locator("#message")).to_contain_text("Please type a question")
            page.fill("#question", question)
            with pages.expect_page() as opened: page.click("#send")
            opened.value.wait_for_url(address); opened.value.close()
            expect(page.locator("#message")).to_contain_text(f"{name} opened"); expect(page.get_by_role("radio", name=name)).to_be_checked()
        self.assertEqual(page.evaluate("navigator.clipboard.readText()"), question)
        page.click("#new"); expect(page.locator("#hint")).to_contain_text("Opens Google")
        self.assertEqual(self.app.job["state"], "idle")   # our own AI was not asked
        click("Gemini"); expect(page.locator("#modes")).to_be_visible(); expect(page.locator("#hint")).to_contain_text("checks every sentence")
        page.goto(page.url + "files"); expect(page.locator("#aibox .picks label", has_text="Google")).to_be_hidden()
        self.assertEqual(self.problems, [])

    def test_a_page_opened_as_a_file_finds_the_app(self):
        page, here = self.page, Path(__file__).parents[1] / "src/intelliresearch"
        for path in ("", "files", "projects", "system"):   # never in the running app
            page.goto(self.address + path); expect(page.locator("#notapp")).to_have_count(0)
        running = []
        answer = lambda route: route.fulfill(content_type="image/svg+xml", body='<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"/>') if running else route.abort()
        page.route("http://127.0.0.1:8765/here.svg*", answer); page.route("http://127.0.0.1:8770/here.svg*", lambda route: route.abort())
        page.route("http://127.0.0.1:8765/files", lambda route: route.fulfill(body="the app"))
        page.goto((here / "app.html").as_uri()); expect(page.locator("#notapp")).to_contain_text("Start App.bat")
        page.goto((here / "files.html").as_uri()); expect(page.locator("#notapp")).to_be_visible()
        running.append(1); page.wait_for_url("http://127.0.0.1:8765/files", timeout=6000)   # by itself, once the app runs
        self.assertEqual(page.request.get(self.address + "here.svg?1").status, 200)

    def test_missing_question_or_document_is_explained(self):
        self.page.click("#send"); expect(self.page.locator("#message")).to_have_text("Please type a question.")
        self.page.fill("#question", "Q"); self.page.locator("#modes label", has_text="Documents").click(); self.page.click("#send")
        expect(self.page.locator("#message")).to_contain_text("add at least one document"); expect(self.page.locator("#drop")).to_be_visible()

    def test_menu_and_phone(self):
        for name, title in (("Files", "Ask your files"), ("Control page", "Your agents"), ("Ask", "What do you want to know?")):
            self.page.locator("#side").get_by_role("link", name=name, exact=True).click()
            expect(self.page.locator("h1")).to_have_text(title); expect(self.page.locator("#side [aria-current]")).to_have_text(name)
        self.page.locator("#side").get_by_role("link", name="Activity").click()
        expect(self.page.get_by_role("heading", name="Activity")).to_be_in_viewport()
        for path in ("/", "/files", "/system"):
            self.page.set_viewport_size({"width": 375, "height": 800}); self.page.goto(self.page.url.split("/", 3)[0] + "//" + self.page.url.split("/", 3)[2] + path)
            self.assertLessEqual(self.page.evaluate("document.documentElement.scrollWidth"), 375, path)
        self.page.goto(self.page.url.rsplit("/", 1)[0] + "/")
        expect(self.page.locator("#new")).to_be_hidden(); self.page.click("#fold"); expect(self.page.locator("#new")).to_be_in_viewport()
        self.page.click("#new"); expect(self.page.locator("#new")).to_be_hidden(); expect(self.page.locator("#send")).to_be_in_viewport()
        self.assertEqual(self.problems, [])


class FilesPage(Page):
    path, llm = "/files", staticmethod(lambda: Model({"sentences": [NOTICE]}))

    def setUp(self):
        super().setUp()
        expect(self.page.locator("#mine")).to_contain_text("No files yet")

    def drop(self, *names):
        self.page.evaluate(DROP, [[n, list(made.files()[n])] for n in names])
        for n in names:
            expect(self.row(n)).to_contain_text("part" if n.endswith(".md") else "", timeout=15000)

    def row(self, name):
        return self.page.locator("#mine li").filter(has=self.page.get_by_text(name, exact=True))

    def test_a_file_just_sent_stays_chosen(self):
        self.drop("contract.md"); expect(self.page.locator("#state")).to_have_text("Uses 1 file.")
        self.assertEqual(self.page.evaluate("chosen.add('justsent'), drawFiles(), chosen.size"), 2)   # not in the list yet
        self.assertEqual(self.page.evaluate("seen.add('justsent'), drawFiles(), chosen.size"), 1)   # deleted since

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



class ProjectsPage(Page):
    path = "/projects"
    llm = staticmethod(lambda: Model({"sentences": [
        {"text": "The rent is 700 euros.", "heading": "Q1", "file": "F2", "kind": "stated", "cites": [{"passage": "P2", "quote": "The rent is 700 euros."}]},
        {"text": "The rent is 500 euros.", "heading": "Q1", "file": "F1", "kind": "stated", "cites": [{"passage": "P1", "quote": "The rent is 500 euros."}]},
        {"text": "Pets are not allowed.", "heading": "Q2", "file": "F2", "kind": "stated", "cites": [{"passage": "P2", "quote": "Pets are not allowed."}]}]}))

    def test_a_whole_project(self):
        page = self.page
        expect(page.locator("#projects")).to_contain_text("No projects yet"); expect(page.locator("#side [aria-current]")).to_have_text("Projects")
        for name, text in (("b.md", "The rent is 500 euros."), ("a.md", "The rent is 700 euros. Pets are not allowed.")):
            self.app.files.receive(io.BytesIO(text.encode()), len(text), name)
        for _ in range(300):
            if not self.app.files.rows("select 1 from files where status in ('queued','reading','indexing')"): break
            page.wait_for_timeout(30)
        page.fill("#newname", "New <b>flat</b>"); page.press("#newname", "Enter")
        expect(page.locator("#name")).to_have_text("New <b>flat</b>")   # shown as text, never as markup
        page.select_option("#addfile", label="b.md"); expect(page.locator("#filelist li")).to_have_count(1)
        page.select_option("#addfile", label="a.md"); expect(page.locator("#filelist li")).to_have_count(2); expect(page.locator("#addfile")).to_be_disabled()
        page.fill("#tasktext", "Call the owner"); page.fill("#due", "2020-01-02"); page.press("#tasktext", "Enter")
        expect(page.locator("#tasks .late")).to_contain_text("Late"); page.get_by_label("Call the owner", exact=True).check(); expect(page.locator("#tasks .late")).to_have_count(0)
        page.fill("#notetext", "Near the school"); page.get_by_role("button", name="Add note").click(); expect(page.locator("#notes")).to_contain_text("Near the school")
        page.click("#askhere")
        expect(page.locator("#state")).to_have_text("Uses 2 files."); expect(page.locator("#inproject")).to_contain_text("New <b>flat</b>")
        page.select_option("#mode", "table"); page.fill("#question", "How much is the rent?\nAre pets allowed?"); page.click("#go")
        rows = page.locator(".cells tr"); expect(rows).to_have_count(3); expect(rows.nth(1)).to_contain_text("a.md"); expect(rows.nth(2)).to_contain_text("Not found in this file")
        page.locator(".cells th button").nth(1).click(); expect(rows.nth(1)).to_contain_text("b.md")   # 500 before 700
        page.locator(".cells th button").nth(2).click(); page.locator(".cells th button").nth(2).click(); expect(rows.nth(2)).to_contain_text("Not found")   # empty cells stay last
        rows.nth(1).locator(".cite").first.click(); expect(page.locator("#parts mark")).to_be_visible()
        with page.expect_download(): page.select_option("#format", "xlsx"); page.click("#save")
        expect(page.locator("#keep")).not_to_have_value("")
        page.click("#side a[href='/projects']"); page.locator("#projects a").click(); expect(page.locator("#answers")).to_contain_text("How much is the rent?")
        page.locator("#answers a").click(); expect(page.locator(".cells")).to_be_visible()   # opens the kept answer
        page.click("#side a[href='/projects']"); page.fill("#words", "school"); page.press("#words", "Enter"); expect(page.locator("#found")).to_contain_text("Note in New")
        page.locator("#found a").click(); expect(page.locator("#name")).to_be_visible(); page.click("#delete")
        expect(page.locator("#projects")).to_contain_text("No projects yet"); self.assertEqual(len(self.app.files.rows("select id from files")), 2)
        self.assertEqual(self.problems, [])


if __name__ == "__main__":
    unittest.main()
