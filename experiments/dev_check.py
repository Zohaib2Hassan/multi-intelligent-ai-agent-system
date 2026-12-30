"""Development check for the fixes: claims from the first benchmark (already judged) plus planted false claims.

This is tuning data. It says nothing about accuracy on new questions.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent / "benchmark"))
import bench
from intelliresearch.board import Board
from intelliresearch.llm import ChatLLM
from intelliresearch.swarm import challenge, verify

PLANTED = [
 ("git:git-gc.adoc", "Running git gc concurrently with another process always corrupts the repository.", "there is a risk of it deleting an object that the other process is using"),
 ("git:git-gc.adoc", "Git notes keep the objects they are attached to alive.", "Note that a note (of the kind created by 'git notes') attached to an object does not contribute in keeping the object alive"),
 ("git:git-worktree.adoc", "A locked worktree can be removed by passing --force once.", "To remove a locked worktree, specify `--force` twice"),
 ("git:git-worktree.adoc", "The repair command can move the main worktree.", "can reestablish the connection with linked worktrees if you move the main worktree manually"),
 ("git:gitfaq.adoc", "rsync is a completely safe way to share a working tree.", "the recommended approach is to use `rsync -a --delete-after`"),
 ("git:BreakingChanges.adoc", "Git 3.0 will be released in 2026.", "The default hash function for new repositories will be changed from"),
 ("git:BreakingChanges.adoc", "Git 3.0 enables Rust by default for the first time.", "In Git 2.55, both build systems will default-enable support for Rust"),
 ("git:BreakingChanges.adoc", "Existing repositories will be converted to sha256.", "thus change the default hash algorithm to \"sha256\" for newly initialized repositories"),
 ("py:library/tempfile.html", "NamedTemporaryFile always deletes its file as soon as it is closed.", "the file is deleted as soon as it is closed"),
 ("py:library/hashlib.html", "scrypt should use hundreds of thousands of SHA-256 iterations.", "hundreds of thousands of iterations of SHA-256 are suggested"),
 ("py:library/pickle.html", "Signing data with hmac makes it safe to unpickle data from untrusted sources.", "Consider signing data with hmac if you need to ensure that it has not been tampered with"),
 ("py:howto/free-threading-python.html", "Free-threaded Python is 8% slower on every platform.", "average overhead ranges from about 1% on macOS aarch64 to 8% on x86-64 Linux systems"),
]
key, verdicts, blind = (bench.load(bench.HERE / f) for f in ("key.json", "verdicts.json", "blind.json"))
known = {(q, t): (verdicts[i]["v"], key[i]["from"]) for q, items in blind.items() for i, t in items.items()}
docs = {r: bench.source(r)[1] for q in bench.load(bench.HERE / "questions.json") for r in q["sources"]}
names = {r.split(":", 1)[1]: r for r in docs}
board, label = Board("(development check)", docs), {}
for q in bench.load(bench.HERE / "questions.json"):
    for e in bench.load(bench.RUNS / f"{q['id']}.json")["entries"]:
        if e["type"] == "observation" and (q["id"], e["content"]) in known:
            v, _ = known[q["id"], e["content"]]
            new = board.add("observation", e["content"], document=names[e["source"]["document"]], evidence=e["source"]["evidence"])
            label[new.id] = (v, "was rejected" if e["status"] == "rejected" else "was accepted")
for ref, claim, quote in PLANTED:
    label[board.add("observation", claim, document=ref, evidence=quote).id] = ("FALSE", "planted")
verify(board)
llm = ChatLLM.from_env()
challenge(board, llm)
tally = {}
for e in board.entries:
    k = (*label[e.id], e.status)
    tally[k] = tally.get(k, 0) + 1
    v, was = label[e.id]
    if (v == "S") != (e.status == "active"):
        print(v, was, "->", e.status, "|", e.content[:120], "|", (e.reason if e.status == "rejected" else "")[:170])
for k in sorted(tally):
    print(k, tally[k])
print("tokens", llm.tokens)
