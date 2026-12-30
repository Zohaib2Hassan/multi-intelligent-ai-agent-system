# Your check: 20 sentences

Judge each sentence against its sources, before opening `verdicts.json`, `RESULTS.md` or `key.json`.
The sample was not drawn at random: it deliberately includes harder cases.

Write one letter after each arrow:

- `S`: the source backs everything the sentence says
- `P`: the main point is backed, but a detail is added, stretched or loses a condition that matters
- `U`: the source contradicts it or does not say it

## After a merge has been reverted, how do you bring that branch's changes back, and what decides which method to use?

- `C:/Program Files/Git/mingw64/share/doc/git-doc/howto/revert-a-faulty-merge.adoc`
- `C:/Program Files/Git/mingw64/share/doc/git-doc/howto/revert-branch-rebase.adoc`

**6.** The provided text does not contain information on how to re-apply changes from a branch after a merge revert has been performed.

→ 

**15.** The provided text does not contain criteria for deciding between re-merging, rebasing, or cherry-picking to restore reverted changes.

→ 

## What does it take to recover a corrupted Git object, and when does recovery not work?

- `C:/Program Files/Git/mingw64/share/doc/git-doc/howto/recover-corrupted-blob-object.adoc`
- `C:/Program Files/Git/mingw64/share/doc/git-doc/howto/recover-corrupted-object-harder.adoc`

**19.** To recover a corrupted Git object, one must identify the object's offset, extract the data using dd, strip the variable-length Git header, and attempt to fix the corrupted byte.

→ 

**29.** Recovery may involve identifying the object's offset, extracting data with dd, stripping the Git header, and attempting to fix the corrupted byte.

→ 

## How did repository maintenance and repacking change in Git 2.50, 2.52, 2.54 and 2.55, and which release brought each change?

- `C:/Program Files/Git/mingw64/share/doc/git-doc/RelNotes/2.50.0.adoc`
- `C:/Program Files/Git/mingw64/share/doc/git-doc/RelNotes/2.52.0.adoc`
- `C:/Program Files/Git/mingw64/share/doc/git-doc/RelNotes/2.54.0.adoc`
- `C:/Program Files/Git/mingw64/share/doc/git-doc/RelNotes/2.55.0.adoc`

**44.** In Git 2.52.0, the 'git maintenance' command introduced a 'geometric' strategy to avoid rebuilding maintenance tasks from scratch.

→ 

## What did Git 2.45, 2.46, 2.47 and 2.48 each change about the reftable backend?

- `C:/Program Files/Git/mingw64/share/doc/git-doc/RelNotes/2.45.0.adoc`
- `C:/Program Files/Git/mingw64/share/doc/git-doc/RelNotes/2.46.0.adoc`
- `C:/Program Files/Git/mingw64/share/doc/git-doc/RelNotes/2.47.0.adoc`
- `C:/Program Files/Git/mingw64/share/doc/git-doc/RelNotes/2.48.0.adoc`

**46.** The reftable backend was updated to give a timeout to the locking code instead of failing on the first failure without retrying.

→ 

**55.** Git 2.46 introduced configuration variables for writing reftable files, added a migration command from the files backend, optimized and simplified reftable writing code, added interoperability tests with jgit, and migrated reftable library tests to the unit test framework.

→ 

## What must someone do to distribute a modified version of Python, and how do the older licences differ?

- `C:/Python314/Doc/html/license.html`

**60.** When modifying Python source code, a distributor must ensure that modified files carry prominent notices stating that the files were changed.

→ 

**61.** To distribute a modified version of Python under the current license, the licensee must retain the PSF License Agreement and the PSF copyright notice, and include a brief summary of the changes made to Python.

→ 

**66.** To distribute a modified version of the Data Files or Software, the copyright and permission notice must appear with all copies or in associated documentation.

→ 

**68.** Older Python licenses, such as the CWI license for versions 0.9.0 through 1.2, require that the copyright notice and permission notice appear in all copies and supporting documentation, rather than requiring a summary of changes.

→ 

**70.** Distributors of modified Python software must also ensure the copyright notice appears in all copies, and both the copyright and permission notices appear in supporting documentation.

→ 

## What was removed or deprecated in Python 3.9 and in Python 3.10 that can break existing code?

- `C:/Python314/Doc/html/whatsnew/3.9.html`
- `C:/Python314/Doc/html/whatsnew/3.10.html`

**108.** Aliases to Abstract Base Classes in the collections module were removed in Python 3.10, and invalid forms of parameterizing collections.abc.Callable that triggered a DeprecationWarning in Python 3.9.1 now raise a TypeError.

→ 

## What problems were found in the Irys blackboard MCP, and which have actually been fixed?

- `E:/Google/IntelliResearchAI/irys-stateful-swarms/mcp_review.md`
- `E:/Google/IntelliResearchAI/irys-stateful-swarms/mcp_redesign.md`

**118.** The server lacked bounds on local path access, allowed unhandled ingestion and output errors, and failed to validate the output_format parameter.

→ 

**122.** The original server used a Gemini-gated wrapper that obscured the state machine, and snapshots were flawed due to missing document text and specific signal fields.

→ 

**123.** Snapshot issues were resolved by implementing a full-fidelity store with proper serialization, and the missing iteration_created field in Signal.to_dict() was added.

→ 

**124.** Implementation issues included bypassing runner integration semantics, an obscuring Gemini-gated wrapper, and flawed snapshots that omitted document text and specific signal fields.

→ 

**135.** The MCP writes artifacts and internal state into the server process current working directory, causing potential pollution and concurrency collisions.

→ 

**138.** The redesign replaced the Gemini-gated wrapper with a new server exposing structured state and implemented per-state lock files to resolve concurrent write issues.

→ 

## Which parts of the Irys swarm design are already built, and which are only proposed?

- `E:/Google/IntelliResearchAI/irys-stateful-swarms/docs/SWARM_INTELLIGENCE.md`
- `E:/Google/IntelliResearchAI/irys-stateful-swarms/docs/LOOP_ARCHITECTURE.md`

**155.** The orchestrator loop, three-tier model cascade, blackboard as shared state, budget governor, curation system, synthesis system, and survival trace system are currently implemented.

→ 
