# Architecture

How the app is really built today. Parts that do not exist yet are listed under [Not built](#not-built).

It is one Python program for one person on one computer, using only the standard library and one SQLite file. The parts have
clear borders, so one can be replaced or moved out later without rewriting the rest.

## Overview

```mermaid
flowchart TB
  subgraph Browser
    Ask["Ask page"]
    Control["Control page"]
  end
  subgraph Program["The app, on 127.0.0.1 only"]
    API["app.py: address checks, input checks, one job at a time"]
    Report["swarm.py: report agents"]
    Team["team.py: specialist team"]
    Improve["improve.py: tests, versions, schedule"]
    Broker["broker.py: reliable messages"]
    Meter["agents.py: registry, measuring, backup model"]
    Rules["verify.py: fixed rules for quotes and numbers"]
    Providers["providers.py and llm.py: AI providers"]
    Store[("store.py: results/system.db")]
  end
  Ask --> API
  Control --> API
  API --> Report & Team & Improve
  Team --> Broker --> Meter
  Report --> Rules
  Report --> Meter
  Improve --> Report
  Meter --> Providers --> AI["Gemini or another provider"]
  Broker & Meter & Improve --> Store
  Store -. live events .-> Browser
```

| Part | Its job | If it fails |
|---|---|---|
| `app.py` | Serves the pages and API. Refuses other websites and oversized or wrong input | The page shows a clear message |
| `swarm.py` | Runs the report agents in order | The report stops with the reason. Nothing unchecked is published |
| `verify.py` | Checks quotes, numbers and versions with fixed rules. No agent can change it | A claim it cannot prove is rejected |
| `search.py` | Decides where to look, finds sources and follows topics | Other searches continue. The failed one is named |
| `team.py` | Chooses specialists, collects answers and objections, joins them | One missing specialist is named; the others continue |
| `broker.py` | Delivers work between agents | One more try, then "not delivered" with the reason |
| `agents.py` | Knows every agent, adds its version, measures each request | Uses the backup model if you chose one |
| `improve.py` | Tests changes and new models, keeps versions, runs the schedule | The old version stays |
| `store.py` | Owns all shared data except report files | Older files are copied, then upgraded |

## A report

```mermaid
flowchart LR
  P[Planner] --> R["Readers, in parallel"] --> C{Checker: fixed rules}
  C -- rejected --> S2["Repairer, one try"] --> C
  C -- passed --> K[Skeptic] --> W[Writer] --> G{Final check: fixed rules} --> Out[Report]
  K -- passed --> F[(Shared knowledge)]
```

These steps depend on each other, so they are normal function calls. What they passed on is written to the messages table afterwards.

## Search and answer

```mermaid
flowchart LR
  Q[Question] --> P{Search planner}
  P -- "common knowledge" --> A0["Quick answer, marked not checked"]
  P -- "needs a search" --> B[Broker] --> F["Search agents, in parallel"]
  F --> D["At most 6 pages or summaries, shortened word for word"] --> R["The report agents and fixed rules above"]
  R -- proof found --> A[Answer with links]
  R -- no proof --> A0
  Q -. "only if switched on" .-> G["Google Search with Gemini: shown, never saved or checked"]
```

- The planner is an AI agent, but code overrules it: a question with words such as "latest", "price" or "2026" is always searched.
- Web pages go through `fetch`, which refuses private addresses, and are read only if the site's robots.txt allows it.
- Replies are kept in memory for ten minutes, so the same search is not repeated. A search that fails is named in the answer.
- Agents are told to compare the dates of sources, because an old page that says "latest" is true only for its own day.
- To add a source, write one function in `search.py`, add it to `_FIND` and `SOURCES`, and name its agent in `agents.py`.

## The specialist team

```mermaid
sequenceDiagram
  participant U as You
  participant C as Coordinator
  participant B as Broker
  participant S as Specialists
  U->>C: question
  C->>C: pick 1 to 3 active specialists
  C->>B: one task each
  B->>S: deliver in parallel
  S-->>C: answers, with ids of checked facts
  C->>B: one review each, if there are 2 or more answers
  B->>S: deliver in parallel
  S-->>C: objections
  C-->>U: one joined answer, marked "not checked by code"
```

### Message contract

| Field | Meaning |
|---|---|
| `id`, `at` | Number and time |
| `run` | The task it belongs to |
| `sender`, `receiver` | Agent ids |
| `kind` | `task`, `review`, `result`, `rejected`, `objection` or `failed` |
| `text` | The content. Agents treat it as data, not as instructions |
| `priority` | 1 (first) to 9 (last) |
| `status` | `queued`, `working`, `done` or `dead` |
| `attempts`, `error` | Tries so far, and why it failed |
| `key` | The same key is never queued twice |

Only tasks and reviews wait in the queue. Results, rejections and objections are stored as a record. If the app closes in the
middle, open messages are marked `dead` at the next start, because whoever asked is no longer waiting.

## Events

Saved first, then sent to open pages through `GET /events` (Server-Sent Events). A page that loses the connection sends the last id
it saw and gets what it missed. Types: `AGENT_CREATED`, `AGENT_STARTED`, `AGENT_STOPPED`, `AGENT_UPDATED`, `AGENT_ERROR`,
`TASK_CREATED`, `TASK_ASSIGNED`, `TASK_COMPLETED`, `TASK_FAILED`, `MODEL_DISCOVERED`, `MODEL_UPDATED`, `KNOWLEDGE_UPDATED`,
`SYSTEM_ALERT` and `INFO`.

## AI providers

Agents ask for `role` and `prompt` and never know which provider answers. A model is written `provider:model`. If a provider refuses
an option such as `temperature`, the request is repeated without it. A key is sent only to its own provider.

Claude uses its own Messages API through `ClaudeLLM`, because its newest models refuse options of the shared format. The app has no
required packages, so this is plain HTTP and not the `anthropic` package. The price of that choice: retries and error texts are our own code.
Irys and Google in the menu are not connected AIs. Pressing send only opens their website: Irys has a waiting list for its API and forbids
automatic use of its website, and Google Search inside Gemini is refused for a free key (HTTP 429).

A Claude key can be typed into the app. It is tried with a free request first, then kept in the Windows settings of that person, like the other
keys. Windows does not encrypt it there. The app never logs it or sends it back to the page. The app never signs in to a website for anyone.

The AI chosen in the menu is saved as the setting `ai_model`. While Claude is chosen, a Gemini model set for one agent waits.

If you choose a backup model, it is used when the first one reports a limit, an outage, a refused key or a missing model. It is off
at first, because the backup gets your documents too.

**Tested:** Gemini, live. The shared code also passes tests against a pretend provider. OpenAI, Claude, Mistral, DeepSeek and Ollama
have **not** been tried with real accounts.

## Improvement

```mermaid
flowchart LR
  A["Problem types from recent work"] --> B["One new instruction"] --> T{"Better score on the fixed test?"}
  T -- no --> X[Not used]
  T -- yes --> H{You approve?}
  H -- no --> X
  H -- yes --> V[New version] --> M{"3 failures in a row?"}
  M -- yes --> O[Old version is back]
```

New models follow the same path. Old versions are kept. The test is one invented case, so it is weak evidence.

## Data

`results/system.db`, one owner per table:

| Table | Holds | Written by |
|---|---|---|
| `messages` | Messages and queue | Broker, agents |
| `calls` | Each AI request: agent, model, version, time, tokens, error | Measuring |
| `knowledge` | Facts that passed every check, with quote, source, link, dates and expiry | Reports |
| `searches` | Each question that was searched, its search words, sources and dates | Search |
| `watches` | Topics you follow | Control page, schedule |
| `problems` | Why claims and sentences were rejected | Reports |
| `versions`, `proposals`, `models` | Agent versions, tested changes, known models | Improvement |
| `specialists`, `paused` | Agents you added or paused | Control page |
| `events`, `settings` | Activity and choices | All parts |

The same fact from the same document is updated, not copied. Facts that another source contradicts are marked. Reports are separate
files. The database is backed up at each start, and copied before its structure changes.

Uploaded files have their own database, `results/files/files.db`, without backups, so a deleted file does not stay in a copy. See [FILES.md](FILES.md).

## Security borders

- The app listens on this computer only and checks the address and origin of every request, which stops other websites from using it.
- Web links to private addresses are refused.
- Documents, agent messages and AI replies are treated as untrusted. They can only become text on a page, never code.
- No agent can change code, files, permissions, keys or the fixed rules. Agents have no tools to run commands.
- There is no login. Anyone who can use this computer account can use the app.

## Checking its health

`GET /health` answers without an AI request: 200 when the database and AI key are ready, 503 when not, with the number of open and
undelivered messages.

## Decisions

1. **One program, not many services.** One person uses it. Several services would add ways to fail and nothing useful.
2. **SQLite, not PostgreSQL, Redis and RabbitMQ.** One file needs no installation and gives safe writes for this load. Change this when
   more than one computer must write at the same time.
3. **A person approves every change.** One small test cannot prove that an improvement is real.
4. **The fixed rules are not an agent.** If agents could change the checks, passing them would mean nothing.
5. **Server-Sent Events, not WebSockets.** Only the server sends news, and browsers reconnect by themselves.

6. **Search results become documents.** A second, weaker way to check web facts would make the main checks pointless.
7. **Google Search stays apart.** Google's terms forbid saving and analysing its results, so they cannot pass through the agents.

## Not built

| Wanted | What it needs first |
|---|---|
| Accounts, roles, syncing between phone and laptop | Cloud hosting, HTTPS, login, PostgreSQL |
| Running on several servers | The step above, then a shared queue instead of SQLite |
| Vector database, knowledge graph | More files than SQLite can search quickly. Optional search by meaning exists for [files](FILES.md) |
| Automatic updates of code and packages, staged releases | A test server and a release pipeline |
| Prometheus, Grafana, tracing | A server that must be watched. `/health` and the Control page cover one computer |
| Standard A2A and MCP connections | An outside agent or tool to connect to |
| Cost in money | A reliable price list per model. Tokens are counted today |
