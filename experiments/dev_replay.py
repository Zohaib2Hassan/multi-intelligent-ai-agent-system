"""Development check: rerun the current checks and writer on claims saved by the second benchmark. Tuning data only."""
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent / "benchmark2"))
import bench2
from intelliresearch.board import Board
from intelliresearch.llm import ChatLLM
from intelliresearch.swarm import challenge, verify, write

b = bench2.bench
wanted = sys.argv[1:] or ["git-maint", "git-reftable", "irys-mcp"]


def replay(q):
    old = b.load(b.RUNS / f"{q['id']}.json")
    board = Board(q["question"], dict(b.source(s) for s in q["sources"]))
    for e in old["entries"]:
        if e["type"] == "observation":
            board.add("observation", e["content"], document=e["source"]["document"], evidence=e["source"]["evidence"])
    llm = ChatLLM.from_env()
    verify(board)
    challenge(board, llm)
    result = write(board, llm)
    lines = [f"## {q['id']}: rejected {len(board.rejected())} of {len(board.entries)} (was {sum(e['status'] == 'rejected' for e in old['entries'])})"]
    lines += [f"  x {e.content[:130]} || {e.reason[:170]}" for e in board.rejected()]
    lines += [f"  proposed: {e.content[:120]}" for e in board.admitted() if e.proposed]
    lines += [f"  = [{s['heading']}] {t['text']}" for s in result.sections for t in s["sentences"]]
    lines += [f"  DROPPED {d['text']} || {d['reason']}" for d in result.dropped]
    return "\n".join(lines)


with ThreadPoolExecutor(2) as pool:
    print("\n".join(pool.map(replay, [q for q in b.load(bench2.HERE / "questions.json") if q["id"] in wanted])))
