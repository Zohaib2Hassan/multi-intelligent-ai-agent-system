"""Second benchmark: lock | run | sheet | score. See PROTOCOL.md. Reuses ../benchmark/bench.py."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
OLD = HERE.parent / "benchmark"
sys.path.insert(0, str(OLD))
import bench                                                        # noqa: E402

bench.HERE, bench.RUNS = HERE, HERE / "runs"
base_compare, base_hashes = bench.compare, bench.hashes


def old_checks():
    """The verifier and skeptic exactly as the first benchmark tested them."""
    folder = OLD / "code-tested"
    spec = importlib.util.spec_from_file_location("ir_old", folder / "__init__.py", submodule_search_locations=[str(folder)])
    module = importlib.util.module_from_spec(spec)
    sys.modules["ir_old"] = module
    spec.loader.exec_module(module)
    return importlib.import_module("ir_old.swarm")


OLD_SWARM = old_checks()


def compare(question, documents, make_llm, workers=3):
    result = base_compare(question, documents, make_llm, workers)
    board, llm = bench.Board(question, documents), make_llm()
    for e in result["entries"]:
        if e["type"] == "observation":
            twin = board.add("observation", e["content"], document=e["source"]["document"], evidence=e["source"]["evidence"])
            twin.id = e["id"]
    OLD_SWARM.verify(board)
    OLD_SWARM.challenge(board, llm)
    result["old_rejected"] = {e.id: e.reason for e in board.entries if e.status == "rejected"}
    result["tokens"]["old"] = llm.tokens
    return result


def hashes():
    result = base_hashes()
    for f in (Path(__file__).resolve(), OLD / "bench.py", *sorted((OLD / "code-tested").glob("*.py"))):
        result[f.relative_to(bench.ROOT).as_posix()] = hashlib.sha256(f.read_bytes()).hexdigest()
    return result


def items_for(result, rng):
    found: dict[str, list[str]] = {}
    for arm in ("off", "on"):
        for section in result[arm]:
            for s in section["sentences"]:
                found.setdefault(s["text"], []).append(arm)
    claims = [e for e in result["entries"] if e["type"] == "observation"]
    old = result["old_rejected"]
    either = [e for e in claims if e["status"] == "rejected" or e["id"] in old]
    accepted = [e for e in claims if e["status"] == "active"]
    for e in rng.sample(either, min(8, len(either))):
        found.setdefault(e["content"], []).extend(
            (["rejected"] if e["status"] == "rejected" else []) + (["old_rejected"] if e["id"] in old else []))
    for e in rng.sample(accepted, min(3, len(accepted))):
        found.setdefault(e["content"], []).append("accepted")
    return found


def score():
    key, verdicts = bench.load(HERE / "key.json"), bench.load(HERE / "verdicts.json")
    missing = [i for i in key if verdicts.get(i, {}).get("v") not in {"S", "P", "U"}]
    if missing:
        sys.exit(f"Not judged yet: {missing}")
    totals, per = {}, {}
    for i, item in key.items():
        for g in item["from"]:
            for box in (totals, per.setdefault(item["question"], {})):
                box.setdefault(g, {"S": 0, "P": 0, "U": 0})[verdicts[i]["v"]] += 1
    runs = [bench.load(p) for p in sorted(bench.RUNS.glob("*.json"))]
    claims = [e for r in runs for e in r["entries"] if e["type"] == "observation"]
    out = {"judged": totals, "per_question": per,
           "claims": {"read": len(claims), "rejected_new": sum(e["status"] == "rejected" for e in claims),
                      "rejected_old": sum(len(r["old_rejected"]) for r in runs)},
           "sentences_removed_by_gate": sum(len(r["on_dropped"]) for r in runs),
           "tokens": {k: sum(r["tokens"][k] for r in runs) for k in ("shared", "off", "on", "old")}}
    bench.save(HERE / "results.json", out)
    print(json.dumps(out, indent=1))


bench.compare, bench.hashes, bench.items_for = compare, hashes, items_for
if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) == 2 else ""
    if command == "lock":
        if (HERE / "lock.json").exists():
            sys.exit("Already locked.")
        bench.save(HERE / "lock.json", {"locked_at": bench.time.strftime("%Y-%m-%d %H:%M:%S %z"),
                                        "model": bench.ChatLLM.from_env().model, "sha256": hashes()})
        print("Locked.")
    elif command in {"run", "sheet", "score"}:
        {"run": bench.run, "sheet": bench.sheet, "score": score}[command]()
    else:
        sys.exit(__doc__)
