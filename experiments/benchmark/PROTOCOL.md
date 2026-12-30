# Benchmark protocol

Written on 29 December 2026, before any benchmark run. `lock.json` holds hashes of this file, the questions
and the source code.

**Question:** do the checks make the published report more faithful to its sources, and what do they cost?

**Documents:** Git's manual, Python 3.14's documentation and one Irys comparison page. None was used to build
or tune the checks. Questions were written from the documents' headings only.

**Two versions, same model, same claims.** For each question the planner and readers run once. Then:

- **Checks off:** the writer gets every claim, and its sentences are published as written.
- **Checks on:** the full system, with the verifier, skeptic and output gate.

**Judging.** Published sentences from both versions, all rejected claims and an equal random sample of accepted
claims are pooled, de-duplicated and shuffled. The judge sees the text and the source, not which version it
came from. Each item is judged against the whole source document:

- `S` supported: the source backs everything the text says
- `P` partly: the main point is backed, but a detail is added, stretched or loses a condition that matters
- `U` unsupported: the source contradicts it or does not say it

**Main result:** the share of published sentences that are not `S`, with checks off and on.
**Costs:** the share of rejected claims that were in fact `S`, sentences published, and tokens used.

**Rules.** All 10 questions count. A question that fails for technical reasons is rerun, and the rerun is
reported. No code or prompt changes between questions. Results are published whatever they show.

**Known weaknesses.** Ten questions is small. Documentation is easier than messy web pages. The judge is an AI
model (Claude), from a different vendor than the model being tested (Gemini), and it also helped build the system. A person should
re-judge a sample.
