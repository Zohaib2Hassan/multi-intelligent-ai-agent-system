"""An offline demo: fictional sources and scripted model replies with planted mistakes.

Only the model replies are scripted. The checks that catch the mistakes are the real ones.
"""
from __future__ import annotations

NOTICE = ("Demo: the sources are fictional and the model replies are scripted, with mistakes planted "
          "on purpose. The checks that caught them are real.")
QUESTION = "How did Northwind Solar perform in 2025, and what are the main risks?"

SOURCES = {
    "annual-report.txt": (
        "Northwind Solar annual report 2025.\nRevenue for 2025 was $48.2 million, an increase of 12% over 2024. "
        "The company employed 310 people at year end.\nOur largest customer accounted for 41% of revenue."),
    "analyst-note.txt": (
        "Independent note on Northwind Solar.\nWe estimate that 2025 revenue was $44.9 million after removing "
        "a one-time licence sale. Panel prices may fall further next year, which could reduce margins."),
}


class ScriptedLLM:
    tokens = 0

    def ask(self, role: str, prompt: str) -> dict:
        if role == "planner":
            return {"questions": ["What was revenue in 2025?", "What are the main risks?",
                                  "How much cash does the company hold?"]}
        if role == "reader" and "annual-report.txt" in prompt:
            return {"claims": [
                {"claim": "Reported 2025 revenue was $48.2 million, up 12%.", "signal": "s1",
                 "quote": "Revenue for 2025 was $48.2 million, an increase of 12% over 2024."},
                {"claim": "One customer provided 41% of revenue.", "signal": "s2",
                 "quote": "Our largest customer accounted for 41% of revenue."},
                {"claim": "The company employed 330 people at year end.", "signal": "s1",   # wrong number
                 "quote": "The company employed 310 people at year end."},
                {"claim": "The company holds $20 million in cash.", "signal": "s3",          # invented quote
                 "quote": "Cash and equivalents stood at $20 million."}]}
        if role == "reader":
            return {"claims": [
                {"claim": "An analyst estimates underlying 2025 revenue at $44.9 million.", "signal": "s1",
                 "quote": "2025 revenue was $44.9 million after removing a one-time licence sale"},
                {"claim": "Panel prices will fall next year.", "signal": "s2",                # overstated
                 "quote": "Panel prices may fall further next year"}]}
        if role == "skeptic":
            return {"reviews": [
                {"id": "e1", "supported": True}, {"id": "e2", "supported": True},
                {"id": "e5", "supported": True},
                {"id": "e6", "supported": False, "reason": 'The source says "may fall", not "will fall".'}],
                "contradictions": [["e1", "e5"]]}
        return {"sections": [
            {"heading": "Performance", "sentences": [
                {"text": "The company reported 2025 revenue of $48.2 million, up 12%.", "cites": ["e1"]},
                {"text": "An independent analyst puts underlying revenue lower, at $44.9 million.", "cites": ["e5"]},
                {"text": "Growth is expected to continue.", "cites": []}]},                   # uncited
            {"heading": "Risks", "sentences": [
                {"text": "Revenue is concentrated: one customer provided 41% of it.", "cites": ["e2"]}]}]}
