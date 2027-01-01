import http.client, io, json, sys, tempfile, threading, time, unittest, zipfile
from pathlib import Path
from unittest import mock
from urllib.parse import quote
sys.path[:0] = [str(Path(__file__).parents[1] / p) for p in ("src", "evals", "tests")]
import make_files as made
import test_app
from intelliresearch import files as files_module, formats, outputs, tables
from intelliresearch.files import Files, fuse, safe_name
from intelliresearch.formats import result

DOCS = made.files()
NOTICE = {"text": "Either side can end the agreement with 60 days notice.", "kind": "stated", "cites": [{"passage": "P3", "quote": "end the agreement with 60 days written notice"}]}


class Model:
    """Gives a fixed answer. The checker agrees unless told otherwise."""
    def __init__(self, reply, refuse=()): self.reply, self.refuse, self.prompts = reply, refuse, {}
    def ask(self, role, prompt):
        self.prompts[role] = prompt
        return {"checks": [{"item": i, "ok": i not in self.refuse} for i in range(1, 30)]} if role == "file-checker" else self.reply


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.files = Files(Path(folder.name) / "files")
        self.addCleanup(self.files.pool.shutdown)
        quick = mock.patch.object(formats, "read_safely", lambda path, name: result(path.read_bytes(), name))   # one test below uses the real one
        quick.start(); self.addCleanup(quick.stop)

    def add(self, *names):
        ids = [self.files.receive(io.BytesIO(DOCS[n]), len(DOCS[n]), n)["id"] for n in names]
        self.wait()
        return ids

    def wait(self):
        for _ in range(500):
            if not self.files.rows("select 1 from files where status in ('queued','reading','indexing')"): return
            time.sleep(0.01)
        self.fail("Files were not read.")


class Reading(unittest.TestCase):
    def test_places_are_exact(self):
        lines = made.CONTRACT.splitlines()
        for p in result(DOCS["contract.md"], "contract.md")["parts"]:
            self.assertEqual(p["text"].splitlines(), "\n".join(lines[p["loc"]["line_start"] - 1:p["loc"]["line_end"]]).strip("\n").splitlines())
        sheet = result(DOCS["sales.xlsx"], "sales.xlsx")["parts"][0]
        self.assertEqual((sheet["loc"]["sheet"], sheet["loc"]["cell_range"]), ("January", "A2:E8"))
        self.assertEqual([p["loc"]["slide"] for p in result(DOCS["water.pptx"], "w.pptx")["parts"]], [1, 2])

    def test_content_decides_the_type(self):
        self.assertEqual(result(DOCS["fake.pdf"], "fake.pdf")["format"], "docx")
        self.assertEqual(result(b"MZ\x90\x00\x03", "photo.png")["status"], "unsupported")
        self.assertEqual(result(DOCS["contract.md"], "contract.docx")["warnings"], ["The name ends in .docx, but the content is Text."])

    def test_large_text_is_cut_with_a_warning(self):
        with mock.patch.object(formats, "MAX_TEXT", 5000):
            got = result(b"word and more words here\n" * 1000, "a.txt")
        self.assertEqual(got["status"], "partial"); self.assertIn("Only the first", got["warnings"][0])
        long = result(b"x" * 10_000, "a.txt")["parts"]
        self.assertEqual("".join(p["text"] for p in long), "x" * 10_000)

    def test_table_with_a_title_dates_and_double_names(self):
        t = result(b"Report 2026\nName,Name,Code\nAnna,B,007\nBen,C,\"1,200\"\n", "a.csv")["tables"][0]
        self.assertEqual((t["columns"], t["rows"], t["first_row"]), (["Name", "Name (B)", "Code"], [["Anna", "B", "007"], ["Ben", "C", 1200]], 3))

    def test_every_damaged_office_file_fails_calmly(self):
        for n in ("sales.xlsx", "garden.docx", "water.pptx"):
            data = DOCS[n]
            for cut in range(0, len(data), max(1, len(data) // 25)):
                self.assertIn(result(data[:cut], n)["status"], ("failed", "unsupported", "supported", "partial"))
                self.assertIn(result(data[:cut] + b"\xff\x00\x13" + data[cut + 3:], n)["status"], formats.REGISTRY["docx"][1:2] + ("partial", "failed", "encrypted", "unsupported"))

    def test_word_text_boxes_hidden_text_headers(self):
        with zipfile.ZipFile(io.BytesIO(DOCS["hidden.docx"])) as z: parts = {n: z.read(n) for n in z.namelist()}
        box = b"<w:p><w:r><w:t>Boxed</w:t></w:r></w:p>"
        parts["word/document.xml"] = parts["word/document.xml"].replace(b"<w:sectPr/>", b'<w:p><w:r><mc:AlternateContent xmlns:mc="m"><mc:Choice>' + box + b"</mc:Choice><mc:Fallback>" + box + b"</mc:Fallback></mc:AlternateContent></w:r></w:p>")
        parts["word/header1.xml"] = b'<w:hdr xmlns:w="w"><w:p><w:r><w:t>Secret draft</w:t></w:r></w:p></w:hdr>'
        got = result(made.archive(parts), "a.docx")
        text = "\n".join(p["text"] for p in got["parts"])
        self.assertEqual((text.count("Boxed"), text.count("Secret draft"), text.count("ZEBRA")), (1, 1, 0))
        self.assertEqual(result(outputs.docx([("text", " ")]), "a.docx")["warnings"], ["No text was found in this file."])

    def test_the_separate_process_stops_slow_files(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "a"; path.write_bytes(DOCS["library.txt"])
            self.assertIn("öffnet", formats.read_safely(path, "library.txt")["parts"][0]["text"])
            self.assertIn("stopped", formats.read_safely(path, "library.txt", seconds=0.001)["warnings"][0])

    def test_pdf_with_and_without_the_package(self):
        with mock.patch.dict(sys.modules, {"pypdf": None}):
            self.assertIn("pip install pypdf", result(b"%PDF-1.7 x", "a.pdf")["warnings"][0])
        page = lambda t: mock.Mock(extract_text=lambda: t)
        fake = mock.Mock(PdfReader=lambda f: mock.Mock(is_encrypted=False, pages=[page("First page with words"), page("")]))
        with mock.patch.dict(sys.modules, {"pypdf": fake}):
            got = result(b"%PDF-1.7 x", "a.pdf")
        self.assertEqual((got["status"], got["parts"][0]["loc"]), ("partial", {"page": 1})); self.assertIn("1 of 2 pages (2)", got["warnings"][0])


@unittest.skipUnless(files_module.has_pdf(), "needs pypdf")
class RealPdf(unittest.TestCase):
    def test_pages_and_warnings(self):
        got = result(DOCS["clinic.pdf"], "clinic.pdf")
        self.assertEqual([(p["label"], p["text"]) for p in got["parts"]], [(f"Page {i}", "\n".join(x)) for i, x in enumerate(made.CLINIC, 1)])
        self.assertEqual((got["status"], got["warnings"], got["meta"]), ("supported", [], {"pages": 3}))
        self.assertIn("1 of 2 pages (2)", result(DOCS["scan.pdf"], "scan.pdf")["warnings"][0])
        self.assertIn("orders for an AI", result(DOCS["orders.pdf"], "a.pdf")["warnings"][0])

    def test_protection(self):
        import pypdf
        for password, status in (("secret", "encrypted"), ("", "supported")):   # only a print lock, without a password, can be read
            w, out = pypdf.PdfWriter(clone_from=io.BytesIO(DOCS["clinic.pdf"])), io.BytesIO()
            w.encrypt(password, "owner", algorithm="RC4-128"); w.write(out)
            self.assertEqual(result(out.getvalue(), "a.pdf")["status"], status)
        with mock.patch("pypdf.PdfReader", side_effect=type("DependencyError", (Exception,), {})("aes")):
            got = result(DOCS["clinic.pdf"], "a.pdf")
        self.assertEqual(got["status"], "encrypted"); self.assertIn("Save a copy", got["warnings"][0])

    def test_damaged_pdfs_fail_calmly(self):
        data = DOCS["clinic.pdf"]
        for cut in range(10, len(data), 120):
            self.assertIn(result(data[:cut], "a.pdf")["status"], ("failed", "partial", "supported"))


class Counting(unittest.TestCase):
    table = {"name": "T", "columns": ["Who", "Pay", "Age"], "first_row": 2, "rows": [["Ann", 0.1, 30], ["Bob", 0.2, 40], ["ann", None, 50], ["Cy", "n/a", 60]]}

    def test_calculations(self):
        go = lambda **p: tables.calculate(self.table, p)
        self.assertEqual((go(operation="sum", column="Pay")["value"], go(operation="sum", column="pay")["skipped"]), (0.3, 2))
        self.assertEqual(go(operation="count", where=[{"column": "Who", "test": "=", "value": "ANN"}])["value"], 2)
        self.assertEqual(go(operation="average", column="Age", where=[{"column": "Age", "test": ">", "value": "30"}])["value"], 50)
        self.assertEqual(go(operation="max", column="Age")["row"], "Who: Cy; Pay: n/a; Age: 60")
        self.assertEqual(go(operation="median", column="Age")["value"], 45)
        split = go(operation="sum", column="Pay", group_by="Who")
        self.assertEqual((split["groups"], split["without"]), ([("Bob", 0.2), ("Ann", 0.1)], ["ann", "Cy"]))   # nothing is left out silently
        for bad in ({"operation": "drop"}, {"operation": ["sum"]}, {"operation": "count", "where": [{"column": "Who", "test": ["="], "value": "x"}]}, {"operation": "sum", "column": "Nope"}, {"operation": "sum", "column": "Who"}, {"operation": "count", "where": [{"column": "Who", "test": "like", "value": "x"}]},
                    {"operation": "correlation", "column": "Pay", "column2": "Who"}, {"operation": "sum", "column": ["Pay"]}):
            with self.assertRaises(ValueError, msg=bad): tables.calculate(self.table, bad)

    def test_arithmetic_runs_no_code(self):
        self.assertEqual(tables.arithmetic("(2 + 3) * 4 - 6 / 3 ** 1"), (18, [2, 3, 4, 6, 3, 1]))
        for bad in ("__import__('os')", "a + 1", "1 / 0", "9 ** 9 ** 9", "[1][0]", "1 if 1 else 2", "", None, "(" * 300, "True + 1", "(-8) ** 0.5"):
            with self.assertRaises(ValueError, msg=bad): tables.arithmetic(bad)

    def test_profile_and_cleaning(self):
        p = tables.profile({"name": "T", "columns": ["A"], "rows": [[1], [1], [None], ["x"]]})
        self.assertEqual((p["duplicates"], p["columns"][0]["type"], p["columns"][0]["empty"]), (1, "mixed", 1))
        self.assertEqual(tables.cleaned({"rows": [[" a  b "], ["a b"], [None]]})[0], [["a b"]])


class Keeping(Base):
    def test_same_content_is_kept_once(self):
        first, = self.add("contract.md")
        again = self.files.receive(io.BytesIO(DOCS["contract.md"]), len(DOCS["contract.md"]), "other.md")
        self.assertEqual((again["id"], again["deduplicated"]), (first, True))
        self.files.process(first); self.files.process(first)   # reading again changes nothing
        self.assertEqual(self.files.rows("select count(*) n from chunks")[0]["n"], 4)
        self.assertEqual(self.files.rows("select count(*) n from words")[0]["n"], 4)

    def test_original_never_changes(self):
        f, = self.add("sales.csv")
        self.files.rename(f, "../../new\u202e name.csv")
        self.assertEqual(self.files.get(f)["name"], "new name.csv")
        self.assertEqual(self.files.original(self.files.get(f)).read_bytes(), DOCS["sales.csv"])
        self.assertEqual([safe_name(n) for n in ("C:\\a\\b.txt", "...", "a<b>\n.txt")], ["b.txt", "file", "a b .txt"])

    def test_broken_uploads_leave_nothing(self):
        for size, data in ((10, b"short"), (0, b""), (formats.MAX_FILE + 1, b"")):
            with self.assertRaises(ValueError): self.files.receive(io.BytesIO(data), size, "a.txt")
        self.assertEqual(self.files.rows("select * from files"), [])
        self.assertEqual(list((self.files.folder / "incoming").iterdir()), [])

    def test_a_crash_is_repaired(self):
        f, = self.add("physics.txt")
        self.files.run("update files set status='reading'"); (self.files.folder / "incoming/half").write_bytes(b"x")
        self.files.recover(); self.wait()
        self.assertEqual(self.files.get(f)["status"], "supported"); self.assertFalse((self.files.folder / "incoming/half").exists())

    def test_delete_leaves_nothing(self):
        keep, gone = self.add("offer.md", "contract.md")
        answers = [self.files.ask("Notice?", ids, "ask", Model({"sentences": [NOTICE]})) for ids in ([gone], [keep])]
        self.assertEqual([a["state"] for a in answers], ["answered", "not_found"])
        out = outputs.export_answer(self.files, answers[0]["id"], "txt")
        table_file, = self.add("sales.csv")
        self.files.delete(gone)
        for where in ("chunks", "tables", "answers", "outputs"):
            self.assertNotIn(gone, json.dumps(self.files.rows(f"select * from {where}"), default=str), where)
        self.assertFalse([p for p in self.files.folder.rglob("*") if p.is_file() and b"Northwind" in p.read_bytes()])
        self.assertFalse((self.files.folder / "outputs" / out["id"]).exists())
        self.assertEqual({f["id"] for f in self.files.overview()["files"]}, {keep, table_file})
        self.assertEqual(self.files.saved(answers[1]["id"])["state"], "not_found")
        with self.assertRaises(ValueError): self.files.detail(gone)

    def test_a_busy_file_is_not_deleted(self):
        f, = self.add("physics.txt"); self.files.run("update files set status='reading'")
        with self.assertRaises(ValueError): self.files.delete(f)

    def test_picture_is_read_only_on_request(self):
        png = b"\x89PNG\r\n\x1a\n" + b"\0" * 30
        f = self.files.receive(io.BytesIO(png), len(png), "a.png")["id"]; self.wait()
        self.assertEqual(self.files.detail(f)["total"], 0)
        sent = []
        self.files.read_picture(f, mock.Mock(tokens=0, _complete=lambda content: sent.append(content) or '{"text": "Total 42 euros\\n[unreadable]"}'))
        self.assertTrue(sent[0][1]["image_url"]["url"].startswith("data:image/png;base64,"))
        self.assertEqual(len(self.files.get(f)["warnings"]), 2); self.assertEqual(self.files.search("euros", [f]), [1])


class Searching(Base):
    def test_words_find_the_right_file(self):
        a, b = self.add("contract.md", "offer.md")
        hit = lambda q, files: [self.files.rows("select file, label from chunks where id=?", i)[0] for i in self.files.search(q, files)]
        self.assertIn("Ending", hit("When is the deposit returned?", [a, b])[0]["label"])
        self.assertEqual({h["file"] for h in hit("agreement", [b])}, {b})
        self.assertEqual(self.files.search('" OR text:* NEAR(', [a]), [])
        self.assertEqual(fuse([[1, 2, 3], [3, 1]])[:2], [1, 3])

    def test_meaning_helps_and_a_failure_does_not_stop_the_search(self):
        a, = self.add("contract.md")
        self.files.embed_with = lambda texts: [[1, 0] if "deposit" in t or "money back" in t else [0, 1] for t in texts]
        self.files.run("insert into settings values('meaning','on')"); self.files.embed_missing()
        best = self.files.search("money back", [a])[0]
        self.assertIn("deposit", self.files.rows("select text from chunks where id=?", best)[0]["text"])
        self.files.embed_with = None
        self.assertTrue(self.files.search("deposit", [a]))   # no key, so only words

    def test_real_shape_of_the_embedding_reply(self):
        reply = io.BytesIO(json.dumps({"data": [{"index": 1, "embedding": [0, 2]}, {"embedding": [3, 0]}]}).encode())   # Google leaves out index 0
        self.files.key = "k"
        with mock.patch.object(files_module._OPENER, "open", return_value=reply):
            self.assertEqual([list(memoryview(v).cast("f")) for v in self.files._embed(["a", "b"])], [[1, 0], [0, 1]])

    def test_long_files_are_chosen_from(self):
        text = "".join(f"Paragraph {i} talks about weather and fields of grain.\n\n" * 20 for i in range(60)) + "The hidden treasure lies in Karachi.\n"
        f = self.files.receive(io.BytesIO(text.encode()), len(text), "long.txt")["id"]; self.wait()
        parts, total = self.files.choose("Where is the treasure?", [f], False)
        self.assertLess(len(parts), total); self.assertTrue(any("Karachi" in p["text"] for p in parts))
        self.assertLessEqual(sum(len(p["text"]) for p in self.files.choose("sum", [f], True)[0]), 60_000)


class Answering(Base):
    def test_checked_answer_with_places(self):
        f, = self.add("contract.md")
        model = Model({"sentences": [NOTICE, {**NOTICE, "text": "It ends with 90 days notice."}, {**NOTICE, "text": "See https://evil.example now."}, {"text": "No source."}, "x"]})
        a = self.files.ask("How long is the notice?", [f], "ask", model)
        self.assertEqual([i["text"] for i in a["items"]], [NOTICE["text"]])
        self.assertEqual([r["reason"] for r in a["removed"]], ["Not in its quote: 90.", "It holds a link that is not in its quote.", "It has no source."])
        c = a["citations"][0]
        self.assertEqual((c["n"], c["label"], a["items"][0]["cites"]), (3, "Ending the agreement, lines 8-11", [1]))
        self.assertEqual(self.files.saved(a["id"]), a); self.assertEqual(self.files.invalid(a), [])
        self.files.run("update chunks set text='changed' where id=?", c["chunk"])
        self.assertEqual(self.files.invalid(a), [1])
        with self.assertRaises(ValueError): outputs.export_answer(self.files, a["id"], "txt")

    def test_a_slide_title_is_part_of_the_proof(self):
        f, = self.add("water.pptx")
        say = lambda text, passage: {"text": text, "cites": [{"passage": passage, "quote": "Homes used 41% of the water" if passage == "P1" else "Repair 12 pipes before June"}]}
        a = self.files.ask("Water?", [f], "ask", Model({"sentences": [say("Homes used 41% of the water in 2025.", "P1"), say("In 2024 homes used 41% of the water.", "P1"), say("Repair 12 pipes in 2025.", "P2")]}))
        self.assertEqual([i["text"] for i in a["items"]], ["Homes used 41% of the water in 2025."])
        self.assertEqual(a["citations"][0]["quote"], "Water use in 2025 ... Homes used 41% of the water"); self.assertEqual(self.files.invalid(a), [])

    def test_second_check_must_say_yes(self):
        f, = self.add("contract.md")
        for refuse in ((1,),):
            a = self.files.ask("Notice?", [f], "ask", Model({"sentences": [NOTICE]}, refuse))
            self.assertEqual((a["state"], len(a["removed"])), ("not_found", 1)); self.assertTrue(a["close"] is not None)

    def test_file_text_cannot_leave_its_marks(self):
        f, = self.add("marks.txt")
        model = Model({"sentences": []})
        self.files.ask("Soup?", [f], "ask", model)
        inside = model.prompts["file-answerer"].split("Files:", 1)[1].rsplit("The user's question:", 1)[0]
        self.assertEqual(inside.count("<<"), 1); self.assertIn("< <end 000000000000>>", inside)

    def test_calculations_come_from_code(self):
        f, = self.add("sales.xlsx")
        a = self.files.ask("Total units?", [f], "ask", Model({"calculations": [{"table": "T1", "operation": "sum", "column": "Units"}, {"table": "T9", "operation": "sum", "column": "Units"}],
            "sentences": [{"text": "The total is 99.", "cites": [{"passage": "P1", "quote": "Units: 10"}]}]}))
        self.assertEqual([(i["value"], i["rows"], i["skipped"]) for i in a["items"]], [(34, 7, 1)]); self.assertEqual(len(a["removed"]), 2)
        p, = self.add("physics.txt")
        m = lambda e: {"label": "Speed", "expression": e, "cites": [{"passage": "P1", "quote": "travels 150 metres in 12 seconds"}]}
        a = self.files.ask("Speed?", [p], "ask", Model({"maths": [m("150 / 12"), m("151 / 12"), m("open('x')")]}))
        self.assertEqual([i["value"] for i in a["items"]], [12.5]); self.assertEqual(len(a["removed"]), 2)

    def test_wrong_requests(self):
        f, bad = self.add("contract.md", "broken.docx")
        for args in (("", [f], "ask"), ("q", [], "ask"), ("q", ["nope"], "ask"), ("q", [bad], "ask"), ("q", [f], "hack"), ("q", [f], "compare"), ("q" * 1001, [f], "ask"), ("q", f, "ask"), ("q", [f] , None)):
            with self.assertRaises(ValueError, msg=args): self.files.ask(*args, Model({}))
        self.assertEqual(self.files.ask("q", [f], "ask", Model({"sentences": 5, "maths": [3], "calculations": [None]}))["state"], "not_found")

    def test_every_download_opens(self):
        f, g = self.add("contract.md", "sales.csv")
        tricky = {"text": 'The deposit is 2,500 euros <b>& "more"</b> *now*', "heading": "=Costs", "cites": [{"passage": "P3", "quote": "The deposit of 2,500 euros is returned"}]}
        a = self.files.ask("=HYPERLINK? <script>", [f, g], "study", Model({"sentences": [tricky], "calculations": [{"table": "T1", "operation": "sum", "column": "Units", "group_by": "Region"}]}))
        self.assertEqual(len(a["items"]), 2)
        for kind in outputs.TYPES:
            out = outputs.export_answer(self.files, a["id"], kind)
            data, name, _ = outputs.fetch(self.files, out["id"])
            self.assertTrue(name.endswith("." + kind)); self.assertEqual(result(data, name)["format"], kind)
            if kind == "html": self.assertNotIn(b"<script>", data)
            if kind == "csv": self.assertIn(b"'=Costs", data)
            if kind == "xlsx": self.assertNotIn(b"<f>", zipfile.ZipFile(io.BytesIO(data)).read("xl/worksheets/sheet1.xml"))
        (self.files.folder / "outputs" / out["id"]).write_bytes(b"changed")
        with self.assertRaises(ValueError): outputs.fetch(self.files, out["id"])
        self.assertTrue(outputs.problem(b"", "txt", [])); self.assertTrue(outputs.problem(b"PK\x03\x04", "docx", [])); self.assertTrue(outputs.problem(b"abc", "txt", ["other words"]))
        clean = outputs.export_table(self.files, g, 1, "xlsx")
        self.assertEqual(len(result(outputs.fetch(self.files, clean["id"])[0], "a.xlsx")["tables"][0]["rows"]), 6)


class Web(test_app.LocalApp):
    """The same journey through the real web server. Inherited tests run in test_app."""
    def upload(self, name, data, **headers):
        c = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        c.request("POST", "/api/files/upload", data, {"X-File-Name": quote(name), **headers})
        r = c.getresponse(); out = r.status, json.loads(r.read()); c.close()
        return out

    def test_whole_journey(self):
        self.addCleanup(self.app.files.pool.shutdown)
        self.assertIn("Ask your files", self.call("GET", "/files")[1])
        status, new = self.upload("Vertrag ä.md", DOCS["contract.md"])
        self.assertEqual(status, 202)
        for _ in range(300):
            f = self.call("GET", f"/api/files/{new['id']}")[1]
            if f["status"] == "supported": break
            time.sleep(.02)
        self.assertEqual((f["name"], f["total"]), ("Vertrag ä.md", 4))
        self.app.make_llm = lambda: Model({"sentences": [NOTICE]})
        status, a = self.call("POST", "/api/query", {"question": "Notice?", "files": [new["id"]], "mode": "ask"})
        self.assertEqual((status, a["state"]), (200, "answered"))
        out = self.call("POST", "/api/exports", {"answer": a["id"], "format": "txt"})[1]
        self.assertIn("60 days", self.call("GET", out["url"])[1])
        self.assertEqual(self.call("POST", f"/api/files/{new['id']}/rename", {"name": "b.md"})[0], 200)
        self.assertEqual(self.call("DELETE", f"/api/files/{new['id']}", Origin="https://evil.example")[0], 403)
        self.assertEqual(self.call("DELETE", f"/api/files/{new['id']}")[0], 200)
        for path in (f"/api/files/{new['id']}", f"/api/answers/{a['id']}", out["url"], "/api/exports/..%2f..%2fLICENSE", "/api/exports/../../LICENSE", "/api/nothing"):
            self.assertEqual(self.call("GET", path)[0], 404, path)
        self.assertEqual(self.call("GET", "/api/files")[1]["answers"], [])

    def test_other_websites_cannot_use_files(self):
        self.assertEqual(self.upload("a.txt", b"x", Origin="https://evil.example")[0], 403)
        self.assertEqual(self.upload("a.txt", b"x", Host="evil.example")[0], 403)
        self.assertEqual(self.call("GET", "/api/files", Host="evil.example")[0], 403)
        self.assertEqual(self.upload("", b"x")[0], 403)
        self.assertEqual(self.upload("a.txt", b"")[0], 400)
        self.assertEqual(self.app.files.rows("select * from files"), [])
        for path, body in (("/api/query", {}), ("/api/query", {"files": 3}), ("/api/exports", {}), ("/api/meaning", {"on": "x"}), ("/api/files/abc/delete", {}), ("/api/query", []), ("/api/query", {"mode": ["ask"]}),
                           ("/api/exports", {"format": ["txt"]}), ("/api/files/abc/clean-table", {"format": ["csv"], "table": 1})):
            self.assertEqual(self.call("POST", path, body)[0], 400, path)

for name in [n for n in dir(test_app.LocalApp) if n.startswith("test_")]:
    setattr(Web, name, None)

if __name__ == "__main__":
    unittest.main()
