"""Benchmark: lock | run | sheet | score. See PROTOCOL.md."""
from __future__ import annotations

import copy
import hashlib
import json
import os
import random
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT / "src"))
from intelliresearch.board import Board                              # noqa: E402
from intelliresearch.llm import ChatLLM                              # noqa: E402
from intelliresearch.sources import html_text                        # noqa: E402
from intelliresearch.swarm import challenge, plan, read, verify, write  # noqa: E402

PREFIX = {"git": Path(os.environ.get("BENCH_GIT_DOCS", "C:/Program Files/Git/mingw64/share/doc/git-doc")),
          "py": Path(os.environ.get("BENCH_PY_DOCS", "C:/Python314/Doc/html")),
          "irys": ROOT / "irys-stateful-swarms"}
RUNS = HERE / "runs"
SEED = 2026


def save(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def source(ref: str) -> tuple[str, str]:
    kind, name = ref.split(":", 1)
    text = (PREFIX[kind] / name).read_text(encoding="utf-8")
    return name, html_text(text) if name.endswith(".html") else text


def hashes() -> dict[str, str]:
    files = [HERE / "PROTOCOL.md", HERE / "questions.json", *sorted((ROOT / "src/intelliresearch").glob("*.py"))]
    result = {f.relative_to(ROOT).as_posix(): hashlib.sha256(f.read_bytes()).hexdigest() for f in files}
    for q in load(HERE / "questions.json"):
        for ref in q["sources"]:
            result[ref] = hashlib.sha256(source(ref)[1].encode()).hexdigest()
    return result


def compare(question: str, documents: dict[str, str], make_llm, workers: int = 3) -> dict:
    shared, off_llm, on_llm = make_llm(), make_llm(), make_llm()
    board = Board(question, documents)
    plan(board, shared)
    read(board, shared, workers)
    off_board, on_board = copy_board(board), copy_board(board)
    for e in off_board.entries:
        e.verified = e.type == "observation"
    off = write(off_board, off_llm, gate=False)
    verify(on_board)
    challenge(on_board, on_llm)
    on = write(on_board, on_llm)
    return {"question": question, "entries": [e.to_dict() for e in on_board.entries],
            "off": off.sections, "on": on.sections, "on_dropped": on.dropped,
            "tokens": {"shared": shared.tokens, "off": off_llm.tokens, "on": on_llm.tokens}}


def copy_board(board: Board) -> Board:
    twin = Board(board.question, board.documents)
    twin.entries, twin.signals = copy.deepcopy(board.entries), copy.deepcopy(board.signals)
    return twin


def run() -> None:
    if load(HERE / "lock.json")["sha256"] != hashes():
        sys.exit("The code, questions, protocol or sources changed after the lock.")

    def one(q):
        path = RUNS / f"{q['id']}.json"
        if path.exists():
            return f"{q['id']}: already done"
        start = time.monotonic()
        try:
            result = compare(q["question"], dict(source(r) for r in q["sources"]), ChatLLM.from_env)
        except Exception as exc:   # one failed question must not stop the others; a rerun resumes it
            return f"{q['id']}: FAILED {type(exc).__name__}: {exc}"
        gaps = [e["content"] for e in result["entries"] if e["type"] == "gap"]
        if gaps:
            return f"{q['id']}: FAILED, unread parts: {gaps}"
        save(path, result)
        return f"{q['id']}: done in {time.monotonic() - start:.0f}s"

    with ThreadPoolExecutor(3) as pool:
        for line in pool.map(one, load(HERE / "questions.json")):
            print(line, flush=True)


def items_for(result: dict, rng: random.Random) -> dict[str, list[str]]:
    """{text: [where it came from]} for one question."""
    found: dict[str, list[str]] = {}
    for arm in ("off", "on"):
        for section in result[arm]:
            for s in section["sentences"]:
                found.setdefault(s["text"], []).append(arm)
    claims = [e for e in result["entries"] if e["type"] == "observation"]
    rejected = [e for e in claims if e["status"] == "rejected"]
    accepted = [e for e in claims if e["status"] == "active"]
    for label, group in (("rejected", rejected),
                         ("accepted", rng.sample(accepted, min(len(rejected), len(accepted))))):
        for e in group:
            found.setdefault(e["content"], []).append(label)
    return found


def sheet() -> None:
    rng, blind, key, n = random.Random(SEED), {}, {}, 0
    for q in load(HERE / "questions.json"):
        found = items_for(load(RUNS / f"{q['id']}.json"), rng)
        texts = sorted(found)
        rng.shuffle(texts)
        blind[q["id"]] = {}
        for text in texts:
            n += 1
            blind[q["id"]][str(n)] = text
            key[str(n)] = {"question": q["id"], "from": found[text]}
    save(HERE / "blind.json", blind)
    save(HERE / "key.json", key)
    print(f"{n} items to judge in blind.json. Do not open key.json until every item is judged.")


def score() -> None:
    key, verdicts = load(HERE / "key.json"), load(HERE / "verdicts.json")
    missing = [i for i in key if verdicts.get(i, {}).get("v") not in {"S", "P", "U"}]
    if missing:
        sys.exit(f"Not judged yet: {missing}")
    count = {g: {"S": 0, "P": 0, "U": 0} for g in ("off", "on", "rejected", "accepted")}
    per = {}
    for i, item in key.items():
        for g in item["from"]:
            count[g][verdicts[i]["v"]] += 1
            per.setdefault(item["question"], {}).setdefault(g, {"S": 0, "P": 0, "U": 0})[verdicts[i]["v"]] += 1
    tokens = {k: sum(load(p)["tokens"][k] for p in RUNS.glob("*.json")) for k in ("shared", "off", "on")}
    save(HERE / "results.json", {"totals": count, "per_question": per, "tokens": tokens})
    print(json.dumps({"totals": count, "per_question": per, "tokens": tokens}, indent=1))


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) == 2 else ""
    if command == "lock":
        if (HERE / "lock.json").exists():
            sys.exit("Already locked.")
        save(HERE / "lock.json", {"locked_at": time.strftime("%Y-%m-%d %H:%M:%S %z"),
                                  "model": ChatLLM.from_env().model, "sha256": hashes()})
        print("Locked.")
    elif command in {"run", "sheet", "score"}:
        {"run": run, "sheet": sheet, "score": score}[command]()
    else:
        sys.exit(__doc__)
