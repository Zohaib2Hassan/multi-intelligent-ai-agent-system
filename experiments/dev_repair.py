"""Development check of the second try. Tuning data only: prints every repaired claim so a person can read it.

planted: the false claims from dev_check.py. saved: the rejected claims of the Python example runs.
"""
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from intelliresearch.board import Board
from intelliresearch.llm import ChatLLM
from intelliresearch.swarm import challenge, repair, verify


def show(name, board):
    llm = ChatLLM.from_env()
    verify(board)
    before = len(board.rejected())
    repair(board, llm)
    tried = [e for e in board.entries if e.repairs]
    challenge(board, llm)
    by_id = {e.id: e for e in board.entries}
    lines = [f"## {name}: code rejected {before} of {len(board.entries) - len(tried)}, second tries {len(tried)}, "
             f"passed {sum(e.verified is True for e in tried)}, tokens {llm.tokens}"]
    for e in tried:
        lines += [f"{'PASS' if e.verified else 'STOP'} was: {by_id[e.repairs].content[:200]}", f"     now: {e.content[:200]}",
                  f"     quote: {' '.join(e.evidence.split())[:220]}" + ("" if e.verified else f"\n     why: {e.reason[:160]}")]
    lines += [f"original still active: {e.content[:160]}" for e in board.entries if not e.repairs and e.verified and name == "planted"]
    return "\n".join(lines)


def saved():
    docs = {p.name: p.read_text(encoding="utf-8") for p in (ROOT / "datasets/python-upgrade").glob("*.txt")}
    board, seen = Board("What was removed or deprecated in Python 3.9 and 3.10?", docs), set()
    for run in ("python-upgrade-run-1", "python-upgrade-run-2", "python-upgrade"):
        for e in json.loads((ROOT / "examples" / run / "blackboard.json").read_text(encoding="utf-8"))["entries"]:
            key = (e["content"], e["source"]["evidence"])
            if e["type"] == "observation" and key not in seen:
                seen.add(key)
                board.add("observation", e["content"], document=e["source"]["document"], evidence=e["source"]["evidence"])
    return board


def planted():
    """Without quotes, so the code rejects all 12 false claims and the repairer sees every one."""
    import ast
    sys.path.insert(0, str(ROOT / "experiments/benchmark"))
    import bench
    tree = ast.parse((ROOT / "experiments/dev_check.py").read_text(encoding="utf-8"))
    claims = next(ast.literal_eval(n.value) for n in tree.body
                  if isinstance(n, ast.Assign) and n.targets[0].id == "PLANTED")
    board = Board("(development check)", {ref: bench.source(ref)[1] for ref, _, _ in claims})
    for ref, claim, _ in claims:
        board.add("observation", claim, document=ref)
    return board


with ThreadPoolExecutor(2) as pool:
    print("\n".join(pool.map(lambda job: show(*job), [("planted", planted()), ("saved", saved())])))
