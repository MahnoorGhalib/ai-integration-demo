# 🧩 AI Integration Demo: adding AI to an existing helpdesk

**Service: AI features for the software you already have.** You already have a system: a helpdesk, a CRM, an internal tool. Adding AI shouldn't mean rebuilding it. This project takes a working FastAPI + SQLite helpdesk for the fictional online shop **Nordwind Outdoor** and adds five AI features **beside** it, each one switchable in `.env`, with the details that make AI safe to run in production: timeouts, retries, fallbacks, caching, cost tracking, versioned prompts and personal-data masking.

![Demo](assets/demo.gif)

## The business problem

You already have a system that works, and your team knows it. Rebuilding it "with AI" is expensive and risky, and a bolted-on chatbot that breaks when the model is slow, leaks customer data to a provider, or quietly runs up a bill is worse than nothing. The right way is to add AI features to the existing app, one at a time, behind switches, so that the app works exactly as before when the AI is off or failing.

## What it does

**The app (before AI):** a support helpdesk with tickets, customers and orders: a ticket list with filters and keyword search, a ticket page with the conversation, customer and order details, manual category and priority, and a reply box. Replies go to an outbox for the mail system.

**Five AI features, each switchable on or off:**

1. **Auto-tagging:** every new ticket gets a category, priority and sentiment (positive / neutral / negative / angry). They are shown as suggestions, and the agent clicks **Apply** to take them.
2. **Reply suggestions:** a draft reply in the customer's language that uses the customer's real order data (status, carrier, tracking number). The agent edits it and presses **Send**; **nothing is ever sent automatically**.
3. **Ticket summary:** a one-line summary above long threads (3+ messages).
4. **Semantic search:** "similar tickets" and a "similar meaning" search, using local embeddings (fastembed), with a keyword (TF-IDF) fallback.
5. **Daily digest:** ticket counts, top issues and angry customers as e-mail-ready text. The figures are computed in code; the model only writes the text.

**The integration details (the point of the project):**

| Concern | How it's handled |
|---|---|
| One clean interface | The app only talks to `helpdesk.ai.AIService`; nothing else calls a model. Every method returns a result or `None` and never raises |
| Feature flags | `AI_ENABLED` plus one switch per feature in `.env`. Off means the original page, the original API and no model calls |
| Timeouts and retries | A time limit per attempt, retries with exponential back-off, then a fallback: no tags, "write it yourself", a plain digest, or keyword search |
| Caching | SQLite cache keyed by feature, prompt version, provider, model and the masked prompt, with a TTL. A prompt change or a new message never serves an old answer |
| Cost logging | Tokens (from the provider, or estimated) and cost per call, per feature, with your prices from `.env` |
| Versioned prompts | `ai/prompts/<feature>/v1.md`, `v2.md` …; pin a version with `AI_PROMPT_VERSIONS=reply=v1`. The version is logged with every call |
| Privacy | Names, e-mail addresses, phone numbers and IBANs are masked before anything goes to the model, and put back in the answer |
| Admin page | `/admin/ai`: calls, cache hits, errors, tokens, cost and average latency per feature, recent errors, and the daily digest |
| Separate data | AI results live in their own tables (`ai_ticket_tags`, `ai_cache`, `ai_usage`, `ai_embeddings`); the helpdesk tables are unchanged |

## Architecture

```mermaid
flowchart LR
    U([Support agent<br/>browser]) --> W[Helpdesk web app<br/>FastAPI + Jinja]
    W --> S[Helpdesk service<br/>tickets, orders, replies]
    S --> DB[(SQLite<br/>helpdesk tables)]
    W -->|only entry point| AI[ai.AIService<br/>5 features + feature flags]
    AI --> P[Versioned prompts<br/>prompts/feature/vN.md]
    AI --> C[AI client]
    C --> M[Mask personal data]
    M --> K{Cache?}
    K -->|hit| R[Unmask answer]
    K -->|miss| L[LLM call with time limit<br/>retries + back-off]
    L -->|demo / Gemini / Ollama / OpenAI| R
    L -->|failed| F[Fallback<br/>app keeps working]
    C --> LOG[(ai_usage<br/>tokens, cost, errors)]
    AI --> E[Embeddings<br/>fastembed or keyword]
    AI --> AIDB[(SQLite<br/>ai_* tables)]
    LOG --> A[Admin page<br/>usage, cost, errors]
    S -->|agent presses Send| O[(Outbox)]
```

## Before and after

| | Before (AI off) | After (AI on) |
|---|---|---|
| New ticket | Lands as "new": an agent reads it and sets the category and priority | Category, priority and sentiment are suggested at once; angry customers stand out; one click applies them |
| Answering | Agent writes every reply from scratch and looks up the order | Draft in the customer's language with the real order status and tracking number; the agent edits and sends |
| Long threads | Read the whole conversation | One-line summary on top |
| Finding related cases | Keyword search only | "Similar tickets" on every ticket, plus search by meaning |
| Team lead's morning | Counts tickets by hand | E-mail-ready digest: counts, top issues, angry customers |
| When the AI is slow or down | (no AI) | Same as before: the feature steps aside, the error is logged, the app keeps working |
| Code changes to the original app | – | None in the helpdesk logic (`service.py`); AI calls only at the edges in `web.py` |

**Before:** the helpdesk with `AI_ENABLED=false`

![Before](assets/before.png)

**After:** the same ticket with AI tags, a summary, similar tickets and an edited reply draft

![Screenshot](assets/screenshot.png)

| Part | File | What it does |
|---|---|---|
| Helpdesk (before AI) | `src/helpdesk/service.py`, `db.py` | Tickets, customers, orders, replies, outbox, keyword search |
| Web app | `src/helpdesk/web.py`, `templates/`, `static/` | HTML pages and the JSON API; checks the switches and handles `None` |
| AI interface | `src/helpdesk/ai/__init__.py` | `AIService`: the five features, validation (Pydantic), fallbacks, usage report |
| AI client | `src/helpdesk/ai/client.py` | Masking, cache, time limit, retries, token and cost logging |
| Masking | `src/helpdesk/ai/masking.py` | Names, e-mails, phones and IBANs to placeholders, and back |
| Prompts | `src/helpdesk/ai/prompts/` | Versioned prompt files and their loader |
| Models | `src/helpdesk/ai/llm.py`, `demo.py` | `complete(system, user)` for demo, Gemini, Ollama and OpenAI |
| Search | `src/helpdesk/ai/embeddings.py` | fastembed vectors or the TF-IDF fallback |
| Demo data | `src/helpdesk/seed.py` | 30 customers, 80 orders, 60 tickets (English and German), fixed seed |
| CLI | `src/helpdesk/cli.py` | `seed`, `serve`, `tag`, `digest`, `usage`, `features` |

## Setup

Requires Python 3.11+. Windows (PowerShell or Command Prompt):

```bat
git clone https://github.com/MahnoorGhalib/ai-integration-demo.git
cd ai-integration-demo
python -m venv .venv
.venv\Scripts\activate
pip install -e ".[dev]"
copy .env.example .env
```

On macOS / Linux use `source .venv/bin/activate` and `cp .env.example .env`.

For semantic search with real embeddings (the first run downloads a multilingual embedding model of a few hundred MB):

```bat
pip install -e ".[embeddings]"
```

Without it, "similar tickets" uses the keyword fallback.

Pick the model in `.env`:

| Option | Cost | Steps |
|---|---|---|
| **Demo** (default) | Free, offline | Nothing to do. Rules give sensible results for all 60 demo tickets |
| **Gemini** | Free tier | Get a key at [Google AI Studio](https://aistudio.google.com/apikey), set `LLM_PROVIDER=gemini` and `GOOGLE_API_KEY` |
| **Ollama** | Free, runs locally | Install [Ollama](https://ollama.com), run `ollama pull llama3.1:8b`, set `LLM_PROVIDER=ollama` |
| **OpenAI** | Paid | Set `LLM_PROVIDER=openai`, `OPENAI_API_KEY` and `OPENAI_MODEL` |

> Gemini's free tier is for demo data only, because Google may use free-tier prompts to improve its products. For real customer data, use Ollama or a paid plan with a data-processing agreement. Personal data is masked either way.

Set `AI_PRICE_INPUT_PER_1M` and `AI_PRICE_OUTPUT_PER_1M` to your provider's current prices, so the cost figures are right (the defaults are example values).

## Usage

```bat
helpdesk serve
```

Open http://localhost:8000. The demo database is created on first start.

- **Tickets:** the list, with AI tags and sentiment when auto-tagging is on.
- **A ticket:** AI tags (**Apply to ticket**), the summary for long threads, **✨ Suggest a reply** (edit it, then **Send reply**), and similar tickets.
- **New ticket:** create one as if the customer had written in, and watch the tags appear.
- **AI usage:** `/admin/ai`, with calls, cost, errors and the daily digest.

To see the app "before": set `AI_ENABLED=false` in `.env` and restart. Or switch features off one at a time.

```bat
helpdesk seed
helpdesk tag --all
helpdesk digest --day 2026-11-30
helpdesk usage
helpdesk features
```

`seed` rebuilds the demo database. `tag --all` tags the tickets from before AI was switched on (run it once).

Exit codes: `0` ok, `1` the feature is switched off or the AI was unavailable, `2` bad input.

The API:

| Method | Path | What it does |
|---|---|---|
| GET | `/api/tickets?status=&category=&q=` | List tickets (with their AI tags) |
| POST | `/api/tickets` | Create a ticket; it's auto-tagged when the feature is on |
| GET / PATCH | `/api/tickets/{id}` | One ticket with its customer, orders and messages / update status, category, priority |
| POST | `/api/tickets/{id}/replies` | **An agent sends a reply**: the only way anything reaches the outbox |
| POST | `/api/tickets/{id}/ai/tags` | Tag (or re-tag with `?force=true`) |
| POST | `/api/tickets/{id}/ai/reply-suggestion` | A draft only: `"sent": false`, never stored |
| GET | `/api/tickets/{id}/ai/summary` | One-line summary of a long thread |
| GET | `/api/tickets/{id}/ai/similar`, `/api/ai/search?q=` | Similar tickets / search by meaning |
| GET | `/api/ai/digest?day=` | The daily digest |
| GET | `/api/admin/ai-usage`, `/api/health` | Usage, cost and errors / which features are on |

A switched-off AI endpoint answers `404 {"detail": "The AI feature 'reply' is switched off."}`. When the AI fails, an endpoint still answers `200`, with the fallback (for example `"available": false`).

## Tests

```bat
pytest -q
ruff check .
```

71 tests, fully offline:

- **Every feature on and off:** each switch alone, the master switch, pages without any AI elements, AI endpoints answering 404 when off.
- **AI failures:** timeouts and errors (with retries, exponential back-off and recovery after a short outage), bad model output (empty, not JSON, invalid values). The app still creates tickets, shows pages, gives a "write it yourself" message, the plain digest, and lets agents send replies.
- **Caching:** hit and miss, TTL expiry, and the cache key including the prompt version and the input.
- **Personal-data masking:** names, e-mails, phones and IBANs replaced and restored; nothing personal in any prompt across all features; masking switch.
- **Cost logging:** estimated and provider-reported tokens, the cost formula, the usage report.
- **API endpoints:** create, list, read, update, reply, validation (404 / 422), health, usage, digest page.
- **No automatic sending:** every AI action leaves the outbox empty; only an agent's Send writes to it, and the edited draft is what goes out.
- **The demo model:** tags agree with the support team's own categories on all 45 tickets they triaged, and with their priority on at least 38; every ticket gets tags and a draft in its language; the digest figures come from code.
- **Semantic search** with stored vectors, the fallback when embeddings fail, and versioned prompts.
- **CLI exit codes** and reproducible demo data.

CI (GitHub Actions) runs `ruff`, `pytest`, `helpdesk seed`, `helpdesk tag --all` and `helpdesk digest`, and checks that the digest reports "off" when `AI_ENABLED=false`.

## Design decisions

- **AI beside the app, not inside it.** The helpdesk logic didn't change. AI results live in their own tables and are joined in at the edges, so removing the AI later is as easy as switching it off.
- **Suggest, never act.** Tags are suggestions to apply, replies are drafts to edit. The only code path that writes to the outbox is an agent's Send, and a test proves it.
- **Every AI call can fail.** Each feature has a fallback that is the "before" behaviour, so a provider outage is a logged error, not an incident.
- **The model writes words; code does facts.** Digest numbers, order data and categories come from the database; the model only phrases them. Output is validated with Pydantic before it's stored.
- **Privacy by default.** The model sees `[CUSTOMER_FIRST_NAME]` and `[PHONE_1]`, not the real values. Embeddings run locally, so they need no masking.
- **Cost is visible from day one.** Every call is logged with its feature, prompt version, tokens, cost, latency and status, so "what does this cost us?" has an answer.
- **Prompts are code.** Versioned files, logged with every call and part of the cache key. A new version can be tried for one feature and rolled back with one setting.

## Limitations

- AI calls run inside the web request (with a time limit). At higher volume, tagging and digests belong in a background job queue (for example RQ, Celery or a cron job), so a slow model never delays a page.
- A timed-out model call can't be cancelled mid-flight: its thread finishes in the background and its answer is ignored.
- Token counts are estimated (about 4 characters per token) for providers that don't report usage, including the demo model.
- Masking uses known customer data plus patterns. Personal data that a customer types in free form (for example a neighbour's name or a street address) isn't caught; a dedicated tool such as Microsoft Presidio would catch more.
- The keyword fallback finds tickets with the same words, not the same meaning, and doesn't match across languages. Install `.[embeddings]` for real semantic search.
- No login: the helpdesk is a demo without user accounts or roles. The admin page should sit behind authentication in a real deployment.
- SQLite is fine for a demo and small teams; a busy helpdesk would use PostgreSQL (and pgvector for the embeddings).

## License

MIT, © 2026 Mahnoor Ghalib

---

**Work with me:** I build AI agents, chatbots and automations like this one for businesses. See my profile: https://github.com/MahnoorGhalib
