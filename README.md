# Multi-Intelligent AI Agent System

IntelliResearch is a research swarm in which a claim must pass an evidence check before it can reach the report.

## The problem

AI research tools cite sources, but the citations often do not hold up. A 2026 study of deep-research
agents, [Cited but Not Verified](https://arxiv.org/html/2605.06635), measured 39–77% factual accuracy
for the strongest frontier models. Someone still has to open every link and check.

## How it works

| Step | Done by | What it does |
|---|---|---|
| Planner | model | Splits the question into sub-questions |
| Readers | model, in parallel | Extract claims, each with an exact quote |
| Verifier | plain code | Rejects a claim if its quote is not in the source, its numbers are not in the quote, or it says something is missing and the quote does not |
| Repairer | model, then the same code | Gives each claim rejected by the code one second try with a better quote. The first version stays in the report as rejected |
| Skeptic | model | Sees each quote in its context, rejects claims it does not support, and flags contradictions |
| Writer | model | Writes using only the claims that passed |
| Output gate | plain code | Removes sentences with no citation, an unknown citation or an unsupported number, sentences that present a proposal as done, and sentences that credit a change to the wrong version |

All steps share one saved blackboard, using the entry format of
[Irys Stateful Swarms](https://github.com/dl1683/irys-stateful-swarms) (MIT). Rejected claims stay in the
report with the reason.

## Open the app

Needs Python 3.12 or newer. On Windows, double-click **`Start App.bat`**. Your browser opens a page where you type a
question and press Enter, or add your own documents and read the report. On other systems, run `PYTHONPATH=src python3 -m intelliresearch app`.

- **Search** finds public sources by itself. See [below](#search).
- **For anyone:** choose who the report is for: analyst, marketer, product manager, creator or researcher. See [below](#made-for-five-kinds-of-work).
- **Run the offline demo** and **See the Python example** need no API key.
- **Add files**, or drop them on the question box: `.txt`, `.md`, `.html` or `.pdf` files, or the link of a public web page. PDF needs one optional package:
  `py -3 -m pip install pypdf`.
- **Ask another question about this report** answers from the claims that passed, with links to their proof. Each sentence goes
  through the output gate again. If the claims do not answer the question, it says so.
- **Gemini or Claude** in the menu: with Claude you also choose Opus 5.6, Sonnet 5.6 or Haiku 5.5. The choice is used on every page and your documents
  go to that company. The first time, choosing Claude opens a box for your key from the [Claude Console](https://platform.claude.com/). It is saved as
  `ANTHROPIC_API_KEY` in your Windows settings. "Change key" in the model list replaces or removes it. Claude costs money for each question.
- **Irys** and **Google** in the same menu open their own website with your question when you press send. Irys needs you to paste it.
  This app does not check what you read there.
- **Projects** keep the files, answers, reports, notes and tasks of one piece of work together, with one search over everything. No AI reads
  your notes and tasks.
- **Table of answers** on the Files page asks up to 6 questions about up to 10 files at once. Every cell has its source, and the table can be
  sorted and downloaded for Excel or Word.
- **Any topic** adds the best matching English Wikipedia article as a document, so you can get a report with proof about
  almost anything. Very long articles are shortened, and the app says so. Your topic is sent to Wikipedia.
- **Quick** needs no documents. **More detail** makes it longer. It is the model's own answer and is marked "Not checked".
- **Saved reports** lists your earlier reports. Type in the box above it to find one.
- **Documents** uses only what you add. It needs `GEMINI_API_KEY`. The text of your documents is sent to the model provider.
  [`examples/try-me/library-notice.txt`](examples/try-me/library-notice.txt) is an invented document to try it with.

The app runs only on your computer: it accepts connections from this computer alone and refuses other websites.

## Search

You ask one question. A search planner decides whether it needs a search and which agents should look, all at the same time:

| Agent | Looks in | Needs a key |
|---|---|---|
| World news | Wikipedia's list of the events of each day, for the last 7 days, with the newspaper of each event | no |
| News search | Links shared on Hacker News, then opens the original pages. Mostly technology and science | no |
| Release search | endoflife.date, for software versions and support dates | no |
| Paper search | arXiv and Europe PMC (summaries, not whole papers) | no |
| Code search | GitHub | no |
| Background search | English Wikipedia | no |
| Web search | All websites, through Tavily. **Not tried with a real key** | `TAVILY_API_KEY` |
| Google Search | Gemini's own answer with Google Search | a Gemini plan that includes it |

What they find becomes ordinary documents, so every fact passes the same checks as a fact from your own files. The answer links each
sentence to its source, names failed searches, and shows where sources disagree. If the sources prove nothing, it says so and gives
the AI's own answer, marked "Not checked".

- **Without a web search key, some subjects are not covered well**, such as local prices, law, sport and small local news.
- **Google Search is off at first** and shown apart from the checked answer, because Google's terms do not allow saving or analysing its
  results. With the free key used for testing, Google refused every search, so a real Google answer has not been seen in this app.
- At most six sources are read for one question. Pages that forbid programs in robots.txt are skipped.
- Facts from the web are saved with their link and stop being used after 1 to 180 days, depending on the source.
- **Follow a topic** on the Control page to see new releases, papers or news under Activity, while the app is open.
- A few search words from your question are sent to these services.

The checks prove that a sentence matches its source. They do not prove that the source is right, or that no newer page exists.

## Files

Choose **Files** at the top of the app to add Word, Excel, PowerPoint, text, data, code, ZIP and other files, and ask questions about them. You can also compare files, make a summary,
study guide, assignment checklist or code review, calculate over tables, and download the answer. Each sentence links to its exact place in the file. Sentences without proof are removed,
and the app says when your files do not hold the answer. PDF needs the package named above. Scanned PDFs, some protected PDFs and old Office files cannot be read.

[`docs/FILES.md`](docs/FILES.md) explains the steps, file types, safety, limits and tests.

## Made for five kinds of work

| Role | What comes first in the report | A question to start with |
|---|---|---|
| Analyst | Figures, changes and their conditions | Which numbers changed, and by how much? |
| Marketer | Benefits with their proof, and limits to mention | Which benefits can we claim, and what is the proof? |
| Product manager | Problems, status, dates and risks | What is done, and what is only planned? |
| Creator | The most surprising or useful facts, in short sentences | What are the most surprising facts here? |
| Researcher | Findings, methods and limitations | What limitations do the authors state? |

The role is given only to the Planner and the Writer. The Readers, the Skeptic and the code checks are the same for everyone, so a
role cannot get a rejected claim into the report. The roles have been tried by hand, not benchmarked. On the command line, add
`--for analyst`, `marketer`, `pm`, `creator` or `researcher` to the `research` command.

## Agents that work together and improve under control

The **Control page** in the app shows 32 agents: ten that make reports and answers, eight that search, two that read files, and twelve specialists. You can add your own.

- **Team:** a Coordinator picks up to three specialists, gives each a part, lets them object to each other's
  answers, and joins the result. The answer is marked "Not checked by code".
- **Shared knowledge:** claims that pass every check are saved with their quote, source and date. The team can use them.
- **Messages and numbers:** each hand-over, request, failure, time and token count is recorded in `results/system.db` on your computer.
- **Improvement:** for the five AI agents that make reports, the app can write one extra instruction and test it on an invented case
  with known answers. Only a better score reaches you, and only you can approve it. You can go back one version. An update that
  fails three times in a row is undone automatically.
- **New models:** while the app is open, it reads the provider's official model list every six hours. It never switches by itself:
  you test a model for one agent, then decide.

- **Reliable messages:** team work is delivered once, tried again after a failure, and kept with its error if it cannot be delivered.
- **Other AI providers:** save a key for OpenAI, Claude, Mistral or DeepSeek, or use Ollama, to test its models for an agent. You can
  also choose a backup model. Only Gemini has been tried with a real account. Claude has been tested against a pretend server only.

See [the architecture](docs/ARCHITECTURE.md) for how the parts fit together.

This does not train a model or change its weights. The rules that check quotes and numbers are fixed code that no agent can change.
One small test case is weak evidence, and AI replies vary, so a better score can be luck.

**Not built:** user accounts and roles, syncing between devices, cloud hosting, automatic code or
package updates, and vector or graph databases. The app is for one person on one computer.

## Try it from the command line (no API key, nothing to install)

Needs Python 3.12 or newer. In PowerShell, from this folder:

```powershell
$env:PYTHONPATH = "src"
python -m intelliresearch demo
```

The demo uses fictional sources and scripted model replies with planted mistakes. The checks are real.

## A real example

[`examples/python-upgrade/report.html`](examples/python-upgrade/report.html) (download it and open it in a browser) answers what was removed in Python 3.9 and 3.10. It stopped two wrong-version errors, and
also rejected correct claims. [`examples/web-page-pep-594/report.html`](examples/web-page-pep-594/report.html) shows the second try working on a web page.
Read the [notes on the examples](examples/NOTES.md) before relying on them.

## Research your own sources

Put `.txt`, `.md` or `.html` files in a folder and set `GEMINI_API_KEY`. The text of those files is sent
to the model provider.

```powershell
python -m intelliresearch research "Your question" --sources datasets\my-topic
```

For any other OpenAI-compatible server, including a local one, set `IR_BASE_URL`, `IR_MODEL` and, if
needed, `IR_API_KEY`.

## Audit an Irys blackboard

```powershell
python -m intelliresearch audit path\to\blackboard.json --out results\audit.json
```

On the final boards of the six example runs published in the Irys repository (commit `df49048`):

- 6,395 findings: none has its `verified` field set, and none records a contradiction.
- The audit flagged two company-name inconsistencies. Both match items Irys's own scorer marked as missed:
  "Zenith Petrochem" / "Zenith Petrochemical", and "Pinnacle Industrial Solutions" with and without "Inc."

Read this with care. The name check was written after reading about those two misses, so it is not evidence
of performance on unseen data. An empty `verified` field does not mean a finding is wrong. Irys's newer
`src/loop` code already checks quotes and digits when it admits a claim.

## Benchmarks

Two pre-registered tests, 10 questions each, same model and same claims with the checks on and off:

| Published sentences not fully supported | Checks off | Checks on |
|---|---|---|
| [First test](experiments/benchmark/RESULTS.md), easy documentation | 4 of 51 (7.8%) | 3 of 40 (7.5%) |
| [Second test](experiments/benchmark2/RESULTS.md), harder sources, after fixes | 9 of 57 (15.8%) | 6 of 36 (16.7%) |

**Neither test shows that the checks make reports more accurate.** They do catch real errors, such as changes credited
to the wrong software version, but they also reject many good claims. In the second test they left 2 of 10 reports empty.
That bug has since been fixed, but the fix has not been benchmarked.

## Limits

- The code checks prove a quote exists, not that it means what the claim says. The Skeptic judges that, and
  it is a model that can be wrong.
- A source can itself be wrong. This system checks faithfulness to sources, not truth.
- Without a Tavily key it searches only the services in the table above, not the whole web. Wikipedia and other pages can be wrong, and
  the checks only show that a claim matches its page. It cannot read scanned PDFs.
- The second try was added after both benchmarks and has only been checked on development data, not benchmarked.
- It does not notice when two sources describe different versions of the same thing. On the Irys documents it
  reports both $4.64 and $1.30 per task without explaining that they come from different benchmark runs.

## Tests

```powershell
python -m unittest discover -s tests
```

## Licence

MIT, see [LICENSE](LICENSE). Documents from other projects keep their own licences, see [THIRD-PARTY.md](THIRD-PARTY.md).

Built with help from an AI coding assistant.
