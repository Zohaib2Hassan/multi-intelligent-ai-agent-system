# Second benchmark protocol

Written on 29 December 2026, before any run. `lock.json` holds hashes of this file, the questions, the sources, the
benchmark scripts, the current code and the old code.

**Why a second one.** The [first benchmark](../benchmark/RESULTS.md) found no accuracy gain, and 24 of 27 rejected
claims were good. Three causes were fixed. The fixes were tuned on the first benchmark's claims, so they are tested
here on new questions and new documents.

**Questions.** Does the full system publish fewer sentences that are not fully supported? Do the new checks reject
fewer good claims than the old ones?

**Documents.** 10 new questions on documents the first benchmark did not use. They are meant to be harder: several
releases at once, proposals next to finished work, legal text, and informal advice. Questions were written from file
names and headings only, but the author (Claude) may know some of the documents from training. Three questions use
Irys files that belong to the same repository as documents used in early development.

**Same model, same claims.** For each question the planner and readers run once. Then:

- **Checks off:** the writer gets every claim, and its sentences are published as written.
- **Checks on:** the full current system.
- **Old checks:** the verifier and skeptic from the first benchmark run on the same claims. No report is written.

**Judging.** Pooled, de-duplicated and shuffled for each question: every published sentence from both reports, up to 8
random claims from those rejected by the old or the new checks, and up to 3 random claims accepted by the new checks.
The judge sees the text and the source, not where the item came from. The judge searches long documents for the
relevant passages instead of reading every page. Verdicts are the same as before:

- `S` supported: the source backs everything the text says
- `P` partly: the main point is backed, but a detail is added, stretched or loses a condition that matters
- `U` unsupported: the source contradicts it or does not say it

**Main result:** the share of published sentences that are not `S`, checks off and on. We will say the checks helped
only if that share is at least 5 percentage points lower AND at most half as large with checks on. Otherwise we will
say there is no clear difference, or that they made it worse.

**Second result:** the share of sampled rejected claims that were `S`, old checks and new checks, with the total number
each rejected. **Costs:** sentences published and tokens.

**Rules.** All 10 questions count. A technical failure is rerun and reported. No code or prompt changes after the lock.
Verdicts do not change after the key is opened. Results are published whatever they show.

**Known weaknesses.** Ten questions is small. The judge is Claude, which built the fixes and also chose the questions.
All documents are technical or legal English text. A person should re-judge a sample.
