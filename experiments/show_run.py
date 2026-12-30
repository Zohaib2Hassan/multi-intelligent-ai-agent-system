"""Print a finished run for checking by hand: python experiments/show_run.py results/live-2"""
import html
import json
import re
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
folder = Path(sys.argv[1])
for e in json.loads((folder / "blackboard.json").read_text(encoding="utf-8"))["entries"]:
    if e["status"] == "active":
        print(f"{e['id']} {e['type']} {e['contradicts'] or ''} C: {e['content']}\n     Q: {e['source']['evidence']}")
page = (folder / "report.html").read_text(encoding="utf-8").rsplit("<h2>Evidence</h2>", 1)[0].split("<main>")[1]
print("\nREPORT:", html.unescape(re.sub(r"<[^>]+>", " ", page)))
