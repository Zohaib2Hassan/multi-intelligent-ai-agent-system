import json, tempfile, unittest
from pathlib import Path
from intelliresearch import demo
from intelliresearch.audit import audit, load_entries
from intelliresearch.llm import ChatLLM, LLMError, parse_json
from intelliresearch.report import render
from intelliresearch.sources import load_folder
from intelliresearch.swarm import CHUNK_CHARS, chunks, research


class Fake:
    def __init__(self, **replies): self.replies = {"repairer": {}, **replies}
    def ask(self, role, prompt):
        reply = self.replies[role]
        if isinstance(reply, Exception): raise reply
        return reply

DOC = {"a.txt": "The bridge opened in 1932 after nine years of work."}
CLAIM = {"claim": "The bridge opened in 1932.", "quote": "The bridge opened in 1932", "signal": "s1"}

def run(**kw):
    base = dict(planner={"questions": ["When?"]}, reader={"claims": [CLAIM]},
                skeptic={"reviews": [{"id": "e1", "supported": True}]},
                writer={"sections": [{"heading": "H", "sentences": [{"text": "It opened in 1932.", "cites": ["e1"]}]}]})
    return research("When did it open?", DOC, Fake(**{**base, **kw}))


class Pipeline(unittest.TestCase):
    def test_demo_catches_every_planted_mistake(self):
        r = research(demo.QUESTION, demo.SOURCES, demo.ScriptedLLM())
        self.assertEqual([e.id for e in r.board.admitted()], ["e1", "e2", "e5"])
        self.assertEqual({e.id: e.reason.split(":")[0] for e in r.board.rejected()},
                         {"e3": "number_mismatch", "e4": "quote_not_found", "e6": "not_supported"})
        self.assertEqual(r.board.entries[0].contradicts, ["e5"])
        self.assertEqual(len(r.dropped), 1)
        self.assertEqual([s["status"] for s in r.board.signals], ["addressed", "addressed", "open"])

    def test_good_claim_is_published(self):
        self.assertEqual(run().sections[0]["sentences"][0]["cites"], ["e1"])

    def test_silent_skeptic_fails_closed(self):
        r = run(skeptic={})
        self.assertEqual((r.board.admitted(), r.sections), ([], []))

    def test_writer_cannot_invent_citation_or_number(self):
        r = run(writer={"sections": [{"heading": "H", "sentences": [
            {"text": "It is long.", "cites": ["e9"]}, {"text": "It cost 7 million.", "cites": ["e1"]}]}]})
        self.assertEqual((r.sections, len(r.dropped)), ([], 2))

    def test_gate_allows_only_the_cited_documents_version(self):
        docs = {n: f"Git v{v} Release Notes\n * {s} was added to the tool.\n" for n, v, s in
                (("a.adoc", "2.50", "Fast repacking"), ("b.adoc", "2.52", "Safe pruning"))}
        claims = iter([{"claims": [{"claim": "Fast repacking was added.", "quote": "Fast repacking was added to the tool"}]},
                       {"claims": [{"claim": "Safe pruning was added.", "quote": "Safe pruning was added to the tool"}]}])
        llm = Fake(planner={}, skeptic={"reviews": [{"id": i, "supported": True} for i in ("e1", "e2")]},
                   writer={"sections": [{"heading": "H", "sentences": [
                       {"text": "Git 2.50 added fast repacking.", "cites": ["e1"]},
                       {"text": "Git 2.50 added safe pruning.", "cites": ["e2"]}]}]})
        ask = llm.ask
        llm.ask = lambda role, prompt: next(claims) if role == "reader" else ask(role, prompt)
        r = research("What changed?", docs, llm, workers=1)
        self.assertEqual([s["text"] for s in r.sections[0]["sentences"]], ["Git 2.50 added fast repacking."])
        self.assertIn("2.5", r.dropped[0]["reason"])

    def test_change_cannot_move_to_another_version(self):
        docs = {f"new-{v}.txt": f"What's New In Python {v}\nThe {w} call has been removed now.\n"
                for v, w in (("3.10", "foo"), ("3.9", "bar"))}
        claims = iter([{"claims": [{"claim": f"The {w} call was removed.", "quote": f"The {w} call has been removed"}]}
                       for w in ("foo", "bar")])
        llm = Fake(planner={}, skeptic={"reviews": [{"id": i, "supported": True} for i in ("e1", "e2")]},
                   writer={"sections": [
                       {"heading": "Python 3.10", "sentences": [{"text": "Foo was removed.", "cites": ["e1"]},
                                                                {"text": "Bar was removed.", "cites": ["e2"]}]},
                       {"heading": "Python 3.9 and Python 3.10", "sentences": [
                           {"text": "Bar was removed.", "cites": ["e2"]},
                           {"text": "Python 3.10 removed foo and bar.", "cites": ["e1", "e2"]}]}]})
        ask = llm.ask
        llm.ask = lambda role, prompt: next(claims) if role == "reader" else ask(role, prompt)
        r = research("What was removed?", docs, llm, workers=1)
        self.assertEqual([[s["text"] for s in x["sentences"]] for x in r.sections],
                         [["Foo was removed."], ["Bar was removed."]])
        self.assertEqual(len(r.dropped), 2)
        self.assertIn("new-3.9.txt", r.dropped[0]["reason"])

    def test_proposal_cannot_be_reported_as_done(self):
        r = run(skeptic={"reviews": [{"id": "e1", "supported": True, "stage": "proposed"}]},
                writer={"sections": [{"heading": "H", "sentences": [
                    {"text": "The redesign replaced the bridge.", "cites": ["e1"]},
                    {"text": "The redesign proposes a new bridge.", "cites": ["e1"]}]}]})
        self.assertEqual([s["text"] for s in r.sections[0]["sentences"]], ["The redesign proposes a new bridge."])
        self.assertIn("proposal", r.dropped[0]["reason"])
        self.assertEqual(r.board.entries[0].to_dict()["tags"], ["proposed"])

    def test_inline_citations_are_moved_and_still_checked(self):
        r = run(writer={"sections": [{"heading": "H", "sentences": [
            {"text": "It opened in 1932 [e1].", "cites": []}, {"text": "It is long [e1, e9].", "cites": ["e1"]}]}]})
        self.assertEqual(r.sections[0]["sentences"], [{"text": "It opened in 1932.", "cites": ["e1"]}])
        self.assertIn("e9", r.dropped[0]["reason"])

    def test_second_try_is_checked_and_the_rejection_stays_visible(self):
        wrong = {"claim": "The bridge opened in 1933.", "quote": "The bridge opened in 1932", "signal": "s1"}
        fixed = {"id": "e1", "claim": "The bridge opened in 1932.", "quote": "The bridge opened in 1932"}
        r = run(reader={"claims": [wrong]}, repairer={"repairs": [fixed, fixed, {"id": "e9"}, "x"]},
                skeptic={"reviews": [{"id": "e2", "supported": True}]},
                writer={"sections": [{"heading": "H", "sentences": [{"text": "It opened in 1932.", "cites": ["e2"]}]}]})
        self.assertEqual([(e.id, e.repairs) for e in r.board.admitted()], [("e2", "e1")])
        self.assertEqual([e.id for e in r.board.rejected()], ["e1"])
        self.assertIn("Passed on a second try", render(r))

    def test_second_try_cannot_skip_a_check(self):
        wrong = {"claim": "The bridge opened in 1933.", "quote": "The bridge opened in 1932", "signal": "s1"}
        same = {"id": "e1", **wrong}
        for repairer in ({"repairs": [same]}, {"repairs": [{**same, "quote": "It opened in 1933 at last"}]}, LLMError("down")):
            self.assertEqual(run(reader={"claims": [wrong]}, repairer=repairer).board.admitted(), [])
        fixed = {"id": "e1", "claim": "The bridge took nine years.", "quote": "after nine years of work"}
        r = run(reader={"claims": [wrong]}, repairer={"repairs": [fixed]},
                skeptic={"reviews": [{"id": "e2", "supported": False}]})
        self.assertEqual((r.board.admitted(), len(r.board.rejected())), ([], 2))

    def test_reader_failure_is_reported_not_hidden(self):
        r = run(reader=LLMError("down"))
        self.assertIn("could not be read", r.board.gaps()[0].content)
        self.assertIn("could not be read", render(r))

    def test_malformed_replies_do_not_crash(self):
        run(planner={"questions": "x"}, reader={"claims": [3, {"claim": None}, CLAIM, {**CLAIM, "signal": []}]},
            skeptic={"reviews": [1, {"id": []}, {"id": "e1", "supported": "yes"}], "contradictions": [1, ["e1", {}]]},
            writer={"sections": [2, {"sentences": [None]}]})

    def test_report_escapes_source_text(self):
        bad = "<script>alert(1)</script> is in this source text"
        r = research("q", {"a.txt": bad}, Fake(planner={}, reader={"claims": [{"claim": bad, "quote": bad}]},
                     skeptic={"reviews": [{"id": "e1", "supported": True}]}, writer={}))
        self.assertEqual(len(r.board.admitted()), 1)
        self.assertNotIn("<script>", render(r))

    def test_chunks_cover_everything(self):
        text = "".join(chr(33 + i % 90) for i in range(CHUNK_CHARS * 2 + 77))
        self.assertTrue(text.startswith(chunks(text)[0]) and text.endswith(chunks(text)[-1]))
        self.assertEqual(len(chunks("short")), 1)


class Files(unittest.TestCase):
    def test_board_round_trips_into_audit_and_folder_loads(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "board.json"
            run().board.save(path)
            self.assertEqual(audit(load_entries(path))["marked_verified"], 1)
            (Path(d) / "p.html").write_text("<p>Hi<script>x</script></p>", encoding="utf-8")
            (Path(d) / "bad.txt").write_bytes(b"\xff\xfe\xfa")
            docs, skipped = load_folder(Path(d))
            self.assertEqual(docs["p.html"].strip(), "Hi")
            self.assertEqual(len(skipped), 2)

    def test_audit_name_variants(self):
        def e(i, q): return {"id": i, "type": "observation", "content": "x", "source": {"document": "d", "evidence": q}}
        kinds = lambda *qs: sorted(v["kind"] for v in audit([e(str(i), q) for i, q in enumerate(qs)])["name_variants"])
        self.assertEqual(kinds("Zenith Petrochem Industries LLC", "Zenith Petrochemical Industries LLC"), ["spelling"])
        self.assertEqual(kinds("Pinnacle Tools, Inc.", "debtor: Pinnacle Tools"), ["missing_suffix"])
        self.assertEqual(kinds("Canopy Fund II LP", "Canopy Fund III LP"), [])


class Client(unittest.TestCase):
    def test_json_and_url_rules(self):
        self.assertEqual(parse_json('```json\n{"a": 1}\n```'), {"a": 1})
        self.assertEqual(parse_json('[{"claim": 1}]', "claims"), {"claims": [{"claim": 1}]})
        self.assertEqual(parse_json('[{"claims": []}]', "claims"), {"claims": []})
        for bad in ("[1]", "nope", ""):
            with self.assertRaises(LLMError): parse_json(bad)
        with self.assertRaises(LLMError): ChatLLM("http://example.com/v1", "m", "k")
        ChatLLM("http://localhost:11434/v1", "m")
