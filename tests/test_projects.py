"""Projects and the table of answers. No key, no network."""
import io, json, sys, unittest
from pathlib import Path
sys.path[:0] = [str(Path(__file__).parents[1] / p) for p in ("src", "evals", "tests")]
from intelliresearch import formats, outputs, projects
from test_files import Base as FilesBase, Model

REPORTS = [{"id": "app-1", "question": "What changed in Python?"}]
A, B = "The rent is 500 euros. It ends on 1 May 2027.\n", "The rent is 700 euros. Pets are not allowed.\n"


class Base(FilesBase):
    def setUp(self):
        super().setUp()
        self.a, self.b = [self.files.receive(io.BytesIO(t.encode()), len(t), n)["id"] for n, t in (("a.md", A), ("b.md", B))]
        self.wait()

    def act(self, action, **data): return projects.act(self.files, action, data, REPORTS)
    def see(self): return projects.overview(self.files, REPORTS)["projects"]


class Projects(Base):
    def test_everything_of_one_project(self):
        p = self.act("new", name=" Flat ")["id"]
        self.act("change", project=p, name="New flat", about="Find a flat")
        for kind, ref in (("file", self.a), ("file", self.a), ("report", "app-1")): self.act("link", project=p, kind=kind, ref=ref)
        self.act("add", project=p, kind="task", text="Call the owner", due="2027-01-05"); self.act("add", project=p, kind="task", text="Measure"); self.act("add", project=p, kind="note", text="Near <b>school</b>")
        one = self.see()[0]
        self.assertEqual((one["name"], one["about"], [x["name"] for x in one["links"]]), ("New flat", "Find a flat", ["a.md", "What changed in Python?"]))
        tasks = [e for e in one["entries"] if e["kind"] == "task"]
        self.assertEqual([t["text"] for t in tasks], ["Call the owner", "Measure"])   # the one with a date first
        self.act("done", project=p, id=tasks[0]["id"], done=True)
        self.assertEqual([t["text"] for t in self.see()[0]["entries"] if t["kind"] == "task"], ["Measure", "Call the owner"])
        self.files.delete(self.a)   # a deleted file leaves no trace in a project
        self.assertEqual([x["kind"] for x in self.see()[0]["links"]], ["report"]); self.assertEqual(self.files.rows("select ref from links"), [{"ref": "app-1"}])
        self.act("delete", project=p)
        self.assertEqual((self.see(), self.files.rows("select * from links"), self.files.rows("select * from entries"), len(self.files.rows("select id from files"))), ([], [], [], 1))

    def test_wrong_input(self):
        p, other = self.act("new", name="One")["id"], self.act("new", name="Two")["id"]
        self.act("add", project=p, kind="note", text="x"); note = self.see()[1]["entries"][0]["id"]
        for action, data in (("new", {"name": " "}), ("new", {"name": "x" * 81}), ("new", {"name": 5}), ("change", {"project": "no", "name": "x"}), ("link", {"project": p, "kind": "file", "ref": "no"}),
                             ("link", {"project": p, "kind": "files where 1=1--", "ref": self.a}), ("link", {"project": p, "kind": "report", "ref": "no"}), ("link", {"project": p, "kind": ["file"], "ref": self.a}),
                             ("add", {"project": p, "kind": "task", "text": "x", "due": "2027-02-30"}), ("add", {"project": p, "kind": "task", "text": "x", "due": 7}), ("add", {"project": p, "kind": "other", "text": "x"}),
                             ("remove", {"project": other, "id": note}), ("done", {"project": p, "id": "1"}), ("drop", {"project": p}), ("delete", {"project": None})):
            with self.subTest(action=action, data=data), self.assertRaises(ValueError): self.act(action, **data)

    def test_find(self):
        p = self.act("new", name="Flat")["id"]; self.act("add", project=p, kind="note", text="The owner speaks Urdu")
        find = lambda words: [(f["kind"], f["name"]) for f in projects.find(self.files, words, REPORTS)["found"]]
        self.assertEqual(find("URDU owner"), [("note", "The owner speaks Urdu")]); self.assertEqual(find("python"), [("report", "What changed in Python?")])
        self.assertEqual(find("a.md"), [("file", "a.md")]); self.assertEqual(find("nothing like it"), [])
        with self.assertRaises(ValueError): find(" ")


class Table(Base):
    def ask(self, sentences, question="How much is the rent?\n\nAre pets allowed?", refuse=()):
        self.model = Model({"sentences": sentences, "maths": [{"label": "Rent", "expression": "500+700", "cites": [{"passage": "P1", "quote": "The rent is 500 euros."}]}]}, refuse)
        return self.files.ask(question, [self.a, self.b], "table", self.model)

    def cell(self, text, heading, file, passage, quote): return {"text": text, "heading": heading, "file": file, "kind": "stated", "cites": [{"passage": passage, "quote": quote}]}

    def test_cells_come_from_the_file_of_their_quote(self):
        out = self.ask([self.cell("The rent is 700 euros.", "Q1", "F1", "P2", "The rent is 700 euros."),   # the model named the wrong file
                        self.cell("The rent is 500 euros.", "Q1", "F1", "P1", "The rent is 500 euros."),
                        self.cell("Pets are not allowed.", "Q2", "F2", "P2", "Pets are not allowed."),
                        self.cell("The rent is 900 euros.", "Q1", "F2", "P2", "The rent is 700 euros."),   # a wrong number
                        self.cell("It ends on 1 May 2027.", "Q9", "F1", "P1", "It ends on 1 May 2027.")])   # no such question
        self.assertEqual(out["columns"], ["How much is the rent?", "Are pets allowed?"]); self.assertIn("Q2: Are pets allowed?", self.model.prompts["file-answerer"])
        self.assertEqual([(i["heading"], i["file"], i["text"]) for i in out["items"]], [("How much is the rent?", self.a, "The rent is 500 euros."), ("How much is the rent?", self.b, "The rent is 700 euros."),
                                                                                        ("Are pets allowed?", self.b, "Pets are not allowed.")])
        self.assertEqual(len(out["removed"]), 3)
        for kind in outputs.TYPES: outputs.export_answer(self.files, out["id"], kind)   # each one is read back and compared
        rows = formats.result(outputs.build(out, "xlsx"), "t.xlsx")["tables"][0]
        self.assertEqual(rows["columns"], ["File", "How much is the rent?", "Are pets allowed?"]); self.assertIn("Not found in this file", str(rows["rows"]))

    def test_second_check_and_limits(self):
        out = self.ask([self.cell("Pets are not allowed.", "Q2", "F2", "P2", "Pets are not allowed.")], refuse=(1,))
        self.assertEqual((out["state"], out["items"]), ("not_found", []))
        for bad in ("", "\n ", "\n".join(f"Question {i}?" for i in range(7))):
            with self.assertRaises(ValueError): self.ask([], bad)


if __name__ == "__main__":
    unittest.main()
