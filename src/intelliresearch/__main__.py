"""Command line: app | demo | research | audit"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import demo
from .app import serve
from .audit import audit, load_entries
from .llm import ChatLLM, LLMError
from .report import render
from .roles import ROLES
from .sources import load_folder
from .swarm import Result, research


def _publish(result: Result, out: Path, notice: str = "") -> None:
    board = result.board
    board.save(out / "blackboard.json")
    (out / "report.html").write_text(render(result, notice), encoding="utf-8")
    print(f"Passed: {len(board.admitted())}  Rejected: {len(board.rejected())}  "
          f"Sentences removed: {len(result.dropped)}  Unread parts: {len(board.gaps())}")
    second = {e.repairs for e in board.admitted()}
    for entry in board.rejected():
        print(f"  x {entry.content}\n    {entry.reason}{' (passed on a second try)' if entry.id in second else ''}")
    for item in result.dropped:
        print(f"  x {item['text']}\n    {item['reason']}")
    print(f"Report: {out / 'report.html'}")


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="intelliresearch", description="Research that shows its evidence.")
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("app", help="open the app in your browser")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--out", type=Path, default=Path("results"))
    p.add_argument("--no-browser", action="store_true", help="do not open a browser window")
    p = commands.add_parser("demo", help="offline demo with planted mistakes")
    p.add_argument("--out", type=Path, default=Path("results/demo"))
    p = commands.add_parser("research", help="answer a question from a folder of sources")
    p.add_argument("question")
    p.add_argument("--sources", type=Path, required=True)
    p.add_argument("--out", type=Path, default=Path("results/latest"))
    p.add_argument("--for", dest="role", choices=ROLES, default="", help="who the report is for")
    p.add_argument("--workers", type=int, default=4, choices=range(1, 17), metavar="1-16")
    p = commands.add_parser("audit", help="check a finished Irys blackboard")
    p.add_argument("boards", type=Path, nargs="+")
    p.add_argument("--out", type=Path, help="write full results as JSON")
    args = parser.parse_args(argv)
    try:
        if args.command == "app":
            serve(args.port, args.out, not args.no_browser)
        elif args.command == "demo":
            _publish(research(demo.QUESTION, demo.SOURCES, demo.ScriptedLLM()), args.out, demo.NOTICE)
        elif args.command == "research":
            documents, skipped = load_folder(args.sources)
            for reason in skipped:
                print(f"Skipped {reason}", file=sys.stderr)
            llm = ChatLLM.from_env()
            _publish(research(args.question, documents, llm, args.workers, role=args.role), args.out)
            print(f"Model: {llm.model}  Tokens: {llm.tokens}")
        else:
            results = {}
            for path in args.boards:
                r = results[path.as_posix()] = audit(load_entries(path))
                print(f"{path.parent.parent.name or path.name}\n"
                      f"  {r['entries']} findings, {r['marked_verified']} marked checked, "
                      f"{r['contradictions_recorded']} contradictions recorded\n"
                      f"  observations: {r['observations_with_quote']} with a quote, "
                      f"{r['observations_without_quote']} without\n"
                      f"  quote omits a number in the claim: {len(r['number_not_in_quote'])} "
                      f"(often just context, such as a date or filing ID)\n"
                      f"  company-name variants to review: {len(r['name_variants'])}")
                for v in r["name_variants"]:
                    print(f"    {v['kind']}: {' / '.join(v['names'])} ({', '.join(v['entries'][:6])})")
            if args.out:
                args.out.parent.mkdir(parents=True, exist_ok=True)
                args.out.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
                print(f"Full results: {args.out}")
    except (LLMError, ValueError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
