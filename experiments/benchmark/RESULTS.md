# Benchmark results

Run and judged on 29 December 2026 with `gemini-3.1-flash-lite`, following [PROTOCOL.md](PROTOCOL.md).

**The checks did not make the reports measurably more faithful, and most of the claims they rejected were good.**

| | Checks off | Checks on |
|---|---|---|
| Sentences published | 51 | 40 |
| Fully supported | 47 | 37 |
| Partly supported | 4 | 3 |
| Unsupported | 0 | 0 |
| **Not fully supported** | **7.8%** | **7.5%** |
| Tokens, including shared planning and reading | 84,405 | 92,248 (+9%) |

- The readers made 91 claims. The checks rejected 27 (30%).
- **24 of those 27 (89%) were fully supported.** The other 3 were partly supported.
- The output gate removed no sentences.

## Why good claims were rejected

| Reason given | Claims | What happened |
|---|---|---|
| Quote not found | 12 | 8 joined several real passages with "...", which the check allows only when they are close together. 1 more was joined, with a part that did not match. 3 were single quotes that are not in the source. |
| Number not in quote | 7 | Digits in names, such as "Git 3.0", "sha256" and "pbkdf2_hmac", were treated as figures |
| Skeptic said unsupported | 7 | It sees only the quote, not the document around it |
| Quote too short | 1 | The quote was a three-word heading |

The 3 quotes that are not in the source, all about pickle, are the failure this system exists to catch. The claims
attached to them were still mostly right: 1 was fully supported and 2 partly.

## What this does not show

- With no unsupported sentences in either version, there was little for the checks to catch. This test cannot show
  whether they help on harder material.
- Ten questions is small. One sentence either way changes the main result by about 2 percentage points.
- The judge was Claude, which also helped build the system. It did not see which version wrote each sentence.
  A person has not yet re-judged a sample.
- Some verdicts are close calls. For example, item 44 was judged supported although it leaves out a condition
  that the Git manual states. Verdicts were not changed after the key was opened.

## Deviations

The computer app restarted during the run, after 8 of the 10 questions were saved. The last two were run afterwards
with the same locked code. No completed question was rerun, and the hashes in `lock.json` matched when this was written.
The checks have since been changed. The code tested here is kept in `code-tested/`.

Every verdict is in `verdicts.json`, with a reason for each one that is not `S`. Counts per question are in
`results.json`.
