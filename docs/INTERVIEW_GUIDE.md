# Interview guide: AI Integration Demo

## 30-second summary

> "It shows how I add AI to an existing app without rebuilding it. The app is a FastAPI + SQLite helpdesk that works on its own. I added five features: tagging, reply drafts, summaries, semantic search and a daily digest. They sit behind one `AIService` interface and feature flags. Every model call goes through one client that masks personal data, checks a cache, runs with a time limit and retries with back-off, logs tokens and cost per feature, and raises `AIUnavailable` on failure. Each feature catches that and falls back to the pre-AI behaviour. Prompts are versioned files. AI data lives in separate tables. Replies are drafts only: the outbox is written by exactly one code path, an agent's Send. There are 71 offline tests, with a rule-based demo model and four real providers behind a `complete(system, user)` interface."

## Code walk-through

**The app before AI:** `service.py` (`Helpdesk`) and `db.py`, which contain no AI. `send_reply()` is the only function that writes to the `outbox` table, and it requires an agent name.

**`web.py`**: `create_app(settings, ai)` is a factory, which makes it easy to test with injected settings and fake models. HTML pages are rendered with Jinja; the JSON API covers tickets, replies, AI features and usage. AI call sites:
- creating a ticket tags it;
- viewing a ticket tags it if needed and adds the summary;
- the list tags untriaged tickets;
- the admin page writes the digest.

AI endpoints return 404 when their feature is off and 200 with a fallback when the AI fails.

**`ai/__init__.py` (`AIService`)**: the only thing the app imports from `ai/`. Every public method:
- returns `None` when its switch is off (`settings.feature_on`: the master switch AND the feature switch);
- builds the prompt from a versioned file;
- calls the client with a `Masker` built from the customer record;
- validates the output (`Tags`, a Pydantic model with allowed values);
- catches everything and falls back.

The digest computes its figures in SQL and Python; the model only writes the text. A plain template is the fallback.

**`ai/client.py` (`AIClient`)**:
1. Masks the prompt.
2. Builds the cache key: SHA-256 of feature, prompt version, provider, model and the masked system and user prompts. A hit is logged as `cached` with 0 tokens and 0 cost.
3. Submits the call to a thread pool and waits with `future.result(timeout=...)`, up to `retries + 1` attempts, sleeping `backoff * 2^n` in between. The sleep function is injectable, so tests don't wait.
4. Takes token counts from `complete_with_usage()` when the provider reports them; otherwise estimates them at 4 characters per token, and flags that.
5. Computes cost from the configured prices and writes an `ai_usage` row with the status, attempts, latency, masked items and error.
6. Unmasks the answer.

**`ai/masking.py`**: replaces the known customer values first (longest first, so the full name goes before the first name), then patterns: e-mail, IBAN, and phone (at least 8 digits, not a date, not glued to letters, so tracking numbers and order numbers survive). A mapping restores the values in the answer.

**`ai/prompts.py`**: `prompts/<feature>/vN.md` files, with front matter, `## system`, `## user` and `${placeholders}`. `string.Template` keeps the JSON braces in the prompt intact. The newest version is used unless it's pinned in `AI_PROMPT_VERSIONS`.

**`ai/embeddings.py`**: `FastEmbedder` (a multilingual MiniLM via fastembed, local) with vectors stored per model in `ai_embeddings`, so only new tickets are embedded. `KeywordIndex` (TF-IDF cosine) is the fallback when fastembed is missing or fails.

## Integration design: likely questions

**Why one AI module instead of calling the model where it's needed?**
One place for timeouts, retries, masking, caching, logging and provider choice. Changing the provider, adding a guardrail or adding a budget limit touches one file. It also makes the rest of the app testable without a model.

**How do you make sure the app never breaks because of AI?**
Three layers:
1. The client turns every provider problem (timeout, exception, empty answer) into `AIUnavailable` after its retries.
2. Each feature catches that, and also validation errors, and returns the pre-AI behaviour.
3. The web layer treats `None` as "AI off".

Tests inject slow and failing models and check that tickets are still created, pages render and replies can still be sent.

**Why are timeouts implemented with a thread pool?**
It works for any provider SDK, including synchronous ones. The trade-off is that a timed-out thread keeps running until the SDK returns; its answer is discarded. In production, I'd also set the SDK's own HTTP timeout, and move slow features to a job queue.

**What's in the cache key, and why?**
Feature, prompt version, provider, model and the masked prompt. A new prompt version, another model or a new customer message gives a new key, so stale answers are impossible. Masking first means two tickets with identical text after masking share one answer, which saves money. There's also a TTL.

**How do you track cost?**
Per call: tokens (reported by the provider via LangChain's `usage_metadata`, or estimated and flagged), cost from configurable prices, latency, status and attempts, all in `ai_usage`. The admin page and `/api/admin/ai-usage` aggregate it per feature. A budget alarm or a per-day cap would be a few lines in the client.

**How does masking work, and what are its limits?**
Known values from the database are reliable. The pattern-based part covers e-mail addresses, phone numbers and IBANs, and is tuned so order numbers, tracking numbers, prices and dates are kept, because the model needs them. Free-form personal data, such as names of other people or street addresses, needs NER (for example Presidio). Embeddings run locally, so search needs no masking.

**Why versioned prompt files?**
Prompts change behaviour as much as code does. Files can be reviewed in pull requests, compared, pinned per feature and rolled back, and the version is logged with every call, so a quality change can be traced to a prompt change.

**How do you guarantee nothing is sent automatically?**
Structurally: the AI module has no access to the outbox, and drafts are returned, never stored. One function writes to the outbox, and it needs an agent's name. A test runs every AI feature and checks that the outbox stays empty, then sends an edited draft and checks that exactly that text was queued.

**How would you roll this out at a real client?**
Start in shadow mode: tags are logged but not shown, and compared with what agents choose, as the demo test does for 45 triaged tickets. Then switch on one feature for one team, watch cost and error rates on the admin page, and only then widen it. The feature flags make each step reversible.

**What would you change for scale?**
- A job queue for tagging and embeddings, and a scheduled job for the digest.
- PostgreSQL with pgvector.
- Redis for the cache.
- Per-feature budgets and rate limits.
- Structured logs and metrics (OpenTelemetry) instead of only a table.
- Authentication and roles for the admin page.

**How did you test without an API key?**
With a rule-based demo model behind the same interface (it also only sees masked text), plus fakes: slow, broken, flaky, a model that reports its own usage, and a spy that records prompts. The spy proves that no customer's name, e-mail or phone number appears in any prompt.
