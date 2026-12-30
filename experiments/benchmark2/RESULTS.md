# Second benchmark results

Run and judged on 29 December 2026 with `gemini-3.1-flash-lite`, following [PROTOCOL.md](PROTOCOL.md).

**No clear difference in accuracy. The fixes rejected fewer claims, but most rejected claims were still good, and two
of the ten checked reports came out empty.**

| | Checks off | Checks on |
|---|---|---|
| Sentences published | 57 | 36 |
| Fully supported | 48 | 30 |
| Partly supported | 6 | 5 |
| Unsupported | 3 | 1 |
| **Not fully supported** | **15.8%** | **16.7%** |
| Questions with an empty report | 0 of 10 | 2 of 10 |
| Tokens, including shared planning and reading | 188,135 | 246,711 (+31%) |

The protocol set the bar in advance: at least 5 points lower and at most half as large. The result does not meet it.

## Did the fixes help?

Old and new checks ran on the same 170 claims:

| | Old checks | New checks |
|---|---|---|
| Claims rejected | 101 (59%) | 68 (40%) |
| Judged sample of rejected claims | 48 | 36 |
| Fully supported in that sample | 37 (77%) | 25 (69%) |

They rejected a third fewer claims, but a rejected claim was still more likely to be good than bad.

## What went wrong

- **Empty reports.** Release notes name their version in the title ("Git v2.50 Release Notes") or the file name. The
  number check did not look there, so it rejected every claim that said "In Git 2.50.0, ...". The two questions about
  Git releases lost their whole report.
- **Proposals reported as done.** The Irys redesign document only proposes changes. The new Skeptic let through claims
  that they had been made, some of which the old Skeptic had rejected. This is a side effect of the fixes.
- **Rules applied too widely.** Conditions from one bundled component's licence were stated as rules for all of Python.

## What the checks did catch

- 20 claims that things removed in Python 3.9 were removed in 3.10. The old checks caught 19 of them.
- The reader's false claims that a source "does not contain" the answer.
- Rules from the bundled OpenSSL licence presented as Python's licence. Only the new checks caught these.
- 4 sentences removed by the output gate, 3 of which named the wrong Git release. The fourth was correct.

## A flaw in the judging

The judge saw sentences without their section headings. After the key was opened, it turned out that one unchecked
report listed Python 3.9 removals under the heading "Removals in Python 3.10". Two sentences judged supported were
therefore wrong or partly wrong as published. Counting them would make checks off 19.3% (11 of 57) against 16.7%. That
still does not meet the bar. It was found after unblinding, so the main table and the verdicts are unchanged.

## Limits

- Ten questions is small, and one sentence changes the result by 2 to 3 points.
- The judge was Claude, which also built the fixes and chose the questions. No person has re-judged a sample.
- Rates for rejected claims come from a sample of up to 8 per question, not weighted by question size.

## Reruns

`py-licence`, `py-gil` and `py-removed` failed on the first attempt because of network errors and the model's rate
limit. Nothing from those attempts was saved. All three were rerun with the same locked code. The hashes in
`lock.json` matched when this was written.

## Changes since this test

The empty reports are fixed, and sentences that present a proposal as done are now removed by the output gate. This was
checked only on claims saved from this test, so the figures above still stand. One such sentence still got through.
The gate also now removes sentences that credit a change to another version than their source.
The code tested here is kept in `code-tested/`.
