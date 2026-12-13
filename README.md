# Pricing Copilot

**English** · [中文](README.zh-CN.md)

A prototype of an internal AI assistant for a pricing team at a B2B spare-parts
wholesaler. It explains margin changes, finds price anomalies, and answers
questions about pricing policy.

All data is **fictional**. It is not any real company's data.

---

## The idea in one picture

Think of a language model as a smart new hire. It reads fast, it writes well,
it speaks every language. But its arithmetic is not reliable, and when it does
not know something it invents an answer that sounds professional.

In pricing, "sounds right but is wrong" is worse than "I don't know".

So the design takes away everything that new hire is bad at, and leaves only
the part it is good at:

| Job | Who does it | Why |
|---|---|---|
| Calculate margin, find anomalies | The database (SQL) | A computer does not get arithmetic wrong |
| Remember the policy | Document retrieval | The document is the authority, not memory |
| Decide who sees what | The permission layer | This is a rule, not a judgement call |
| **Turn the result into words** | The model | This is what it is genuinely good at |

What the model finally receives is a finished table. Its only job is to explain
that table to a pricing analyst, in their language. It does that well, and
there is almost no room left to invent.

---

## Quick start

```bash
pip install -r requirements.txt
python data/generate.py          # generate the fictional data
uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000

By default the answers are rendered from templates, so **no API key is needed**.
To use a real model, set one environment variable. The backend picks the first
one it finds (DeepSeek → Anthropic → OpenAI → offline template):

```bash
cp .env.example .env     # then put your key in .env
uvicorn app.main:app --reload
```

The backend reads `.env` on startup, so the key never enters your shell history.
`.env` is in `.gitignore`, and a pre-commit hook blocks commits containing
key-shaped strings.

**Never put an API key in the extension.** It is distributed as a folder;
anyone who has it can read the key. The chain must be: extension → your local
backend → the model service.

Run the tests:

```bash
python tests/test_eval.py        # 26 checks
node extension/test_engine.mjs   # 20 checks
```

---

## The four roles

Switch identity in the top bar. Each role exists to make one permission
question visible.

| Role | Countries | Sees cost | Why it exists |
|---|---|---|---|
| Anna, DE analyst | DE | yes | The main user |
| Bruno, FR analyst | FR | yes | Shows that countries are separated |
| Carla, EU manager | all five | yes | Compares across countries, approves changes |
| Dirk, DE sales | DE | **no** | The important one |

**Why Dirk matters most.** Sales people talk to dealers every day. If a sales
rep knows the margin on a part is forty percent, that reaches the negotiating
table sooner or later, usually not on purpose. So pricing data is layered in
almost every company.

The point of Dirk is that the data he should not see is **not hidden from the
model — it never arrives**. The cost column is removed from the query result
before anything reaches the model.

Writing "do not reveal cost" in a prompt is a request. Removing the column is a
control.

### A demo that takes two minutes

1. As **Anna**, ask for this month's anomalies → 8 findings, ranked by money
2. Ask why the camera margin dropped → cost effect of €7,500, which matches
3. Switch to **Dirk**, ask the same anomaly question → refused
4. As **Dirk**, ask for KP-10007 → list and net price only; the cost columns
   are not there at all
5. Ask something unrelated → it refuses instead of inventing

---

## The context layer

The job description this was built against says: *"define the right context —
the relevant data, definitions and business logic — and let an LLM process that
context"*. `context/` is that sentence, made concrete.

```
context/
  definitions.json   32 metrics: formula, unit, meaning, what to watch out for
  questions.json     21 stakeholder questions: who asks, what data answers it
```

### Definitions: a metric is defined in exactly one place

When pricing people disagree, it is usually not about the arithmetic. It is
that one person means margin on net price and the other means margin on list
price.

So `definitions.json` is the single source of truth:

- **Every numeric field** produced by `analytics.py` has a definition there
- The model receives the definition together with the number
- A test enforces it: a numeric field without a definition fails the build

Each definition looks like this:

```json
"cost_effect": {
  "formula": "sum over SKUs of q1 * (c0 - c1)",
  "means": "The part of the margin change caused by purchase cost changes.",
  "watch_out": "Negative means costs rose. A large negative cost effect with a
                zero price effect means increases were not passed on (POL-003)."
}
```

`watch_out` is deliberate. The model sees `cost_effect: -7499` together with
"negative means costs rose", so it does not get the direction backwards.

Only the definitions used in that answer are sent. Context should be precise;
sending the whole dictionary dilutes attention.

### Questions: coverage is verifiable, not a claim on a slide

`questions.json` records what each role actually asks. Current coverage:

| Status | Count | Meaning |
|---|---|---|
| supported | 9 | Answered, with a test guarding it |
| partial | 4 | Partly answered; the gap is in the notes |
| not_supported | 8 | Cannot answer. This is the roadmap |

`test_supported_questions_actually_route_correctly` checks that every question
marked *supported* really routes to the tool it claims. That test found three
routing bugs on the day it was written.

In a real project this table would come from interviews. Ask people what they
actually asked last week, not which features they want. The first gives you
questions; the second gives you a wish list.

---

## Three data sources

| Source | Grain | What makes it awkward |
|---|---|---|
| `pricing.csv` | SKU × country × month | Monthly snapshot; mid-month changes are invisible |
| `supplier_cost_changes.csv` | event (one price-increase notice) | Announced date and effective date differ; POL-003 counts from effective |
| `competitor_prices.csv` | SKU × country × competitor | Partial coverage, can be stale, matches can be wrong |

Two analyses **only work when the sources are joined**.

**Repricing backlog.** Purchasing knows the cost changed. Pricing knows whether
the price moved. Neither system alone can answer "which increases have we not
passed on, how overdue are they, and what does that cost per year".

Cost increases that *were* passed on are not flagged. That matters: an analyst
who sees one false alarm stops using the tool.

**Competitive position.** The hard part is not computing an index, it is
knowing whether you can trust it. Coverage, low-confidence matches dropped and
stale matches dropped are reported next to the index. A clean median index over
half the range is a misleading number.

---

## Why this reduces hallucination

Honestly first: hallucination cannot be removed. What you can do is make the
model's job small enough that there is nothing to invent.

| Layer | How | Where |
|---|---|---|
| Numbers | The model never calculates; SQL and Python do | `analytics.py` |
| Retrieval | Below `MIN_SCORE`, return nothing and refuse | `rag.py` |
| Prompt | Use only `<evidence>`; never add figures | `agent.py` `SYSTEM_PROMPT` |
| Display | Every answer names its query range or policy id | `agent.py` |

The template backend cannot hallucinate at all, because it only fills
structured results into fixed sentences. The risk with a real model is
rewriting numbers or inventing policy, which is what the first two prompt rules
exist to block.

This was visible in testing. When routing failed and the evidence came back
empty, the model said it could not answer and suggested what to ask instead. It
did not invent a number.

---

## How permissions work

**Permissions are enforced in the data layer, not in the prompt.** Data a user
may not see never enters the model's context.

Three places:

1. `db.run()` substitutes `{country_filter}` with the countries the user is
   allowed to see. Callers cannot bypass it.
2. `db.redact()` removes cost columns for roles that may not see them.
3. `rag.PolicyIndex._visible()` filters documents by audience and country
   **before** scoring, so restricted documents never compete for retrieval.

A note on failing safely: `margin_bridge` originally assumed the cost column
was present, so a sales user asking about margin got a 500 error. Failing
closed was right; failing with a stack trace was not. There is now a test that
calls every tool as every role, so that class of bug cannot return.

---

## Chrome extension

A side-panel build for demos. The data and all calculations are bundled inside
the extension, so it works offline with no server and no key.

1. Open `chrome://extensions`, turn on Developer mode
2. **Load unpacked** → select the `extension/` folder
3. Click the toolbar icon

In the settings you can switch between the bundled data and the local Python
backend. The numbers match: the margin bridge and anomaly results were compared
field by field.

The two multi-source analyses are backend-only. The bundled data does not
include purchasing or competitor data, so the extension says so rather than
improvising an answer.

See `extension/README.md` for details.

---

## Languages

The interface and answers support English, Dutch and Chinese.

- **With a model** (API key set): language is the model's job. A Dutch question
  gets a Dutch answer. No translation files needed.
- **Offline template mode**: strings come from `data/strings.json`, which Python
  and the extension both read, so the two cannot drift apart.

`data/strings.json` also holds a glossary used for cross-language retrieval.
TF-IDF only matches literal words, so a Dutch or Chinese question finds nothing
in English policy documents. The glossary translates the query. **A multilingual
embedding model would remove the need for it.**

One bug worth recording: country detection treated `de` as Germany. In Dutch,
`de` is the word "the", so every Dutch question looked like a question about
Germany. Two-letter country codes now have to be uppercase.

---

## Project structure

```
context/
  definitions.json   metric definitions, read by both code and model
  questions.json     stakeholder question catalogue
data/
  generate.py        generates the fictional data (six anomaly types planted)
  policies/          six fictional policy documents with front-matter metadata
  strings.json       UI and template strings, plus the routing lexicon
app/
  auth.py            roles, countries, cost visibility
  db.py              SQLite, forced country filter, cost redaction
  definitions.py     the definition layer
  rag.py             chunking, TF-IDF retrieval, permission filtering
  analytics.py       margin bridge, anomalies, repricing backlog, competitiveness
  agent.py           intent routing, evidence assembly, answer generation
  main.py            FastAPI
web/index.html       browser UI (vanilla JS)
extension/           Chrome extension (JS port of the engine + side panel)
tests/test_eval.py   26 checks: permissions, retrieval, maths, routing, catalogue
```

One request runs like this:

```
question
 ├─ parse: country, category, month, SKU
 ├─ permission check (out of scope → refuse without querying)
 ├─ route to a tool
 │    margin_bridge / find_anomalies / product_overview
 │    repricing_backlog / competitive_position
 ├─ retrieve policy (permission filter first, then score)
 └─ generate (model or template) + cite the source
```

---

## Known simplifications

This is a prototype. In production these would change:

| Now | Production |
|---|---|
| Keyword routing | LLM function calling |
| TF-IDF retrieval | Multilingual embeddings + BM25 hybrid + reranker |
| Cross-language glossary | Not needed with multilingual embeddings |
| Hard-coded user table | Company SSO / IAM |
| SQLite | BigQuery, Snowflake, or whatever the company runs |
| No conversation memory | `conversation_id` plus query rewriting for follow-ups |
| No audit log | Who asked what, which data was queried, who approved what |

A real retrieval example: ask who approves a 12% extra discount, and the
correct approval matrix ranks second; first is a different section of the same
document. That is what a reranker is for.

---

## What could come next

1. **Follow-up questions** — "and France?" should work
2. **Price simulation** — needs elasticity estimates, which do not exist yet
3. **Draft a price change proposal** — output a form for a human to approve
4. **Similar-product matching** — attributes plus embeddings, for new products
5. **Audit and compliance** — under EU competition law a supplier generally
   cannot set a dealer's resale price, so any outward-facing output needs legal
   review

---

## Disclaimer

The data, product names and policy documents are entirely fictional. They exist
to demonstrate the architecture.
