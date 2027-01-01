# Multi-Agent Customer Support System

A portfolio multi-agent customer support system for a fictional e-commerce store, built with **Python 3.12**, **Google ADK 2.x**, **LiteLLM**, **Groq / OpenRouter**, **MCP**, and **A2A**. All deterministic business logic (refund eligibility, currency conversion, access control, atomic writes) lives in plain Python — the LLM handles intent classification, grounded drafting, parameter extraction, and concise case summaries.

> **Status:** Complete and passing CI on `main` (runs **locally** to stay free; Docker and Cloud Run were dropped from scope). Phase 4 evaluation is complete on **`groq/openai/gpt-oss-120b`** (commit `2e6744b`) — see [Evaluation](#evaluation) below.

---

## Problem

Single-prompt support chatbots frequently hallucinate order details, invent store policies, skip approval thresholds, or leak another customer's data. This project demonstrates how to separate **language understanding** from **deterministic enforcement** in a zero-cost portfolio stack:

- Ground order lookups in a **read-only MCP server** scoped out-of-band to the logged-in customer.
- Ground policy answers in **local RAG** over synthetic, labelled policy documents with section citations.
- Enforce every refund rule in **plain Python (`Decimal`)** with a configurable demo reference date (`DEMO_TODAY`) and atomic SQLite transactions.
- Pause high-value (`> INR 5,000` cumulative) and exception refunds for **human approval** via a separate authenticated UI.
- Escalate complaints, appeals, and unanswerable queries to a standalone **A2A** service that owns `tickets.sqlite`.

---

## Conversation and Human Handoff

- **Conversation memory:** the last 6 turns are passed (as untrusted data) to routing, refund extraction and drafting, so follow-ups such as "item 1" work. Refund rules and Confirm are unchanged.
- **Refund status:** "where is my refund?" is answered from the customer's own rows with a fixed template (router call only).
- **Appeals from chat:** linked to the rejected refund when there is exactly one match.
- **Staff ticket queue:** tickets carry the recent conversation; a signed-in approver can read and close them at `/app/approver/tickets`. The escalation service remains the only owner of `tickets.sqlite`.
- **Structured turn logs:** route, model calls, latency and outcome, with no message text or customer ID.
- **React UI** at `/app`: chat, refund request, refund history and appeal, approvals, and tickets.

To use the React UI, build it once and start both services:

```powershell
cd frontend; npm ci; npm run build; cd ..
python -m support_system.a2a_escalation.server   # terminal 1 (needs an API key in .env)
python -m support_system.ui.app                  # terminal 2, then open http://127.0.0.1:8000/app
```

The ticket screen and escalations need the escalation service running, including in mock mode.

> The evaluation below was run at commit `2e6744b`, **before** these changes (the router now has a sixth intent). Rerun it before quoting the numbers for the current code.

---

## Key Features

- **Customer & Approver Web UI (`FastAPI` + `Jinja2`, `autoescape=True`):**
  - `/customer`: simulated `customer_unique_id` login, chat, order/item refund picker (skips LLM extraction, 0 model calls), one-time **Confirm** button, visible `DEMO_TODAY` / synthetic labels, and appeal escalation button.
  - `/approver`: separate PBKDF2-authenticated login, pending refund queue, **Approve**, **Approve without freight**, and **Reject** (with required reason).
  - **`UI_MOCK_MODE=1`:** run and test the entire UI locally with zero API calls (clearly labelled on screen).
- **Six Specialized Flows / Agents** (coordinated by a Python orchestrator, `agents/workflow.py`):
  1. **Router** (`router_agent`) — strict JSON intent classification (`policy`, `order`, `refund`, `refund_status`, `escalate`, `appeal`).
  2. **Policy (RAG)** (`policy_agent`) — answers strictly from retrieved synthetic policy chunks (`EmbeddingRetriever`, `fastembed` `BAAI/bge-small-en-v1.5`, `top_k=5`) with section citations; abstains when ungrounded.
  3. **Order** (`order_agent`) — queries read-only Olist tables via a **stdio MCP server** (`mcp==2.4.1`) with **zero identity parameters** in LLM tool schemas.
  4. **Refund workflow** (`refund_param_agent` + plain Python `refund_rules.py`) — LLM extracts parameters only; plain Python validates ownership, 30-day window (`DEMO_TODAY`), excluded categories, missing category (→ human review), duplicates, rejected items (appeal only), damage-claim freight (→ human review), and cumulative `INR 5,000` threshold. Fixed Python templates render previews/outcomes (**0** explainer/reviewer calls; **0** calls on Confirm).
  5. **Reviewer** (`reviewer_agent`) — strict JSON check validating `policy_agent` and `order_agent` drafts against retrieved chunks / actual turn MCP tool results (max 1 drafting retry; never retries refund writes).
  6. **Escalation (A2A)** (`a2a_escalation/server.py`) — standalone service built with ADK `to_a2a()` + `a2a-sdk==1.4.1`, called via `RemoteA2aAgent` with `Authorization: Bearer <INTERNAL_S2S_TOKEN>`. Verifies order/refund ownership, deduplicates retries via idempotency key, falls back to a template summary if the LLM fails, and exposes only ticket ID + status to the customer.
- **Security & Data Hygiene:**
  - `customer_unique_id` → per-order `customer_id[]` mapping enforced in Python and inside the MCP server.
  - Prompt-injection wrapping (`<untrusted_input>`), strict Pydantic JSON schemas (`extra="forbid"`), thought-part filtering, CSRF tokens, HTML escaping, and no secrets or raw datasets in Git.
- **Mocked Test Suite:** `pytest` covers config, data layer, refund boundaries & concurrency, MCP isolation/read-only guards, RAG retrieval, core agents, refund flow, real A2A client/server, and UI routes with **zero live LLM calls**.

---

## Architecture (Matches Actual Code)

```mermaid
flowchart TB
    Cust["Customer Browser\n(/customer)"] --> UI["FastAPI + Jinja2 UI\nsrc/support_system/ui/app.py"]
    Appr["Approver Browser\n(/approver, PBKDF2 Auth)"] --> UI

    UI -->|"Picker / Confirm\n(0 LLM calls)"| Rules["Refund Rules Engine\nrules/refund_rules.py (Decimal)"]
    UI -->|"Chat turn"| WF["SupportWorkflow\nagents/workflow.py"]

    WF --> Router["router_agent [LLM]\nstrict JSON schema"]
    Router -->|policy| RAG["EmbeddingRetriever [Code]\nfastembed top_k=5"]
    RAG --> PolicyA["policy_agent [LLM]"] --> Rev["reviewer_agent [LLM]\nstrict JSON, max 1 retry"]
    Router -->|order| OrderA["order_agent [LLM]"]
    OrderA -->|"stdio MCP\n(no customer_id in schema)"| MCP["Read-Only MCP Server\nmcp_server/order_server.py"]
    MCP --> StoreDB[("store.sqlite (RO)\nOlist CSVs")]
    OrderA -->|"turn tool results"| Rev

    Router -->|refund| RefParam["refund_param_agent [LLM]\nextract params only"]
    RefParam --> Rules
    Rules --> PreviewTpl["Fixed Template [Code]\n(preview / deny, no reviewer)"]
    Rules -->|"BEGIN IMMEDIATE\natomic write"| RefundDB[("refunds.sqlite (RW)\nsynthetic, is_synthetic=1")]

    Router -->|"escalate / appeal /\nunanswerable / errors"| EscClient["A2AEscalationClient\nRemoteA2aAgent + Bearer token"]
    EscClient -->|"HTTP A2A"| EscSvc["A2A Escalation Service\na2a_escalation/server.py (to_a2a)"]
    EscSvc --> TicketDB[("tickets.sqlite (RW)\nsynthetic, is_synthetic=1")]
    Rev -->|"reviewed answer"| Cust
    EscSvc -->|"fixed ticket ID + status"| Cust

    Router -.->|"LiteLLM"| OR["Groq / OpenRouter\n(eval: groq/openai/gpt-oss-120b)"]
    PolicyA -.->|"LiteLLM"| OR
    OrderA -.->|"LiteLLM"| OR
    RefParam -.->|"LiteLLM"| OR
    Rev -.->|"LiteLLM"| OR
    EscSvc -.->|"LiteLLM\n(template fallback)"| OR
```

---

## Setup & Run (Free Tools Only)

### Prerequisites
- **Python 3.12** (`requires-python = ">=3.12,<3.13"`)
- Free **Groq** API key from https://console.groq.com/keys (or an optional **OpenRouter** key from https://openrouter.ai/keys; set `LLM_PROVIDER=groq` or `LLM_PROVIDER=openrouter` in `.env`)
- Raw datasets downloaded locally into `data/raw/` (git-ignored):
  - **Olist** Brazilian E-Commerce CSVs from Kaggle (`olistbr/brazilian-ecommerce`)
  - **Bitext** Customer Support CSV from Hugging Face (`bitext/Bitext-customer-support-llm-chatbot-training-dataset`)

### Local Virtual Environment

1. **Create `.env` from template** (never commit `.env`):
   ```powershell
   Copy-Item .env.example .env
   ```
   Set `LLM_PROVIDER=groq` and `GROQ_API_KEY` (or `LLM_PROVIDER=openrouter` and `OPENROUTER_API_KEY`), plus `INTERNAL_S2S_TOKEN` for live A2A.

   To generate a PBKDF2 hash for `/approver` (`APPROVER_USERNAME` and `APPROVER_PASSWORD_HASH` in `.env`):
   ```powershell
   python -c "from support_system.ui.security import hash_password; print(hash_password('your-demo-password'))"
   ```

2. **Create and activate a Python 3.12 virtual environment:**
   ```powershell
   py -3.12 -m venv .venv
   .\.venv\Scripts\Activate.ps1
   python -m pip install --upgrade pip
   pip install -e ".[dev]"
   ```
   *(If `py -3.12` is not registered on Windows, pass the full path to your `python.exe` 3.12 binary.)*

3. **Load Olist CSVs into read-only SQLite** (skips `olist_geolocation_dataset.csv`; safe to rerun):
   ```powershell
   python -m support_system.db.loader
   ```

4. **Run the mocked test suite (0 LLM calls):**
   ```powershell
   pytest -v
   ```

5. **Run the UI in mock mode (0 LLM calls):**
   ```powershell
   $env:UI_MOCK_MODE="1"
   python -m support_system.ui.app
   ```
   Open http://127.0.0.1:8000/customer (demo login `customer_unique_id`: `c8460e4251689ba205045f3ea17884a1`, which has 4 delivered Olist orders within 30 days of `DEMO_TODAY=2018-09-01`) or http://127.0.0.1:8000/approver.

6. **Run with live LLM + standalone A2A Escalation service (2 terminals):**
   ```powershell
   # Terminal 1 — A2A Escalation Service (port 8001)
   python -m support_system.a2a_escalation.server

   # Terminal 2 — Web UI (port 8000)
   $env:UI_MOCK_MODE="0"
   python -m support_system.ui.app
   ```

---

## Key Design Decisions & Lessons from Real Bugs

### Major Design Decisions
- **Plain Python for money & rules (`Decimal`):** Refund eligibility, 30-day return window (`DEMO_TODAY`), BRL→INR conversion (`BRL_TO_INR_RATE`), cumulative `INR 5,000` threshold, and `BEGIN IMMEDIATE` atomic confirm writes are never delegated to the LLM.
- **No identity parameters in LLM tool schemas:** `customer_unique_id` is resolved out-of-band in Python and injected into the stdio MCP server process.
- **Fixed deterministic templates for refunds & escalations (ADR-11):** Eliminates explainer/reviewer LLM calls on refund previews/confirmations/tickets, guarantees exact numbers, and prevents leaking internal `ESC-*` trigger codes to customers.
- **Separate SQLite DB ownership:** Olist data is read-only (`store.sqlite`); the main app owns `refunds.sqlite`; the standalone A2A Escalation service owns `tickets.sqlite`.
- **Single FastAPI UI host (ADR-12):** One server hosts `/customer` and `/approver` with PBKDF2 auth, CSRF tokens, Jinja2 autoescaping, and `UI_MOCK_MODE`.
- **Configurable provider (`LLM_PROVIDER=groq|openrouter`):** Supports Groq (`groq/openai/gpt-oss-120b`, used for the final 51-case evaluation) and OpenRouter (`openrouter/nvidia/nemotron-3.5-super-vl:free` optional alternative). OpenRouter-only reasoning parameters are stripped on Groq calls, and fallback is disabled during evaluation.

### What I Learned from Real Bugs
1. **Dependency pin conflicts:** `google-adk[extensions]==2.17.1` conflicted with `litellm==1.115.1` (required `<1.106.3`), and `litellm==1.106.2` needed `mcp` installed explicitly. Fix: pin `google-adk==2.17.1`, `litellm==1.106.2`, and `mcp==2.4.1` together (avoiding compromised `litellm` `1.82.7`/`1.82.8`).
2. **Reasoning prose breaking JSON parsing:** Free reasoning models emitted prose alongside JSON. Fix: pass OpenRouter `response_format` (`json_schema`, `strict: true`), `reasoning: {"effort": "low"}`, `include_reasoning: false`, ignore `thought` parts, and parse with strict Pydantic (`extra="forbid"`) — never scrape `{...}` substrings from text.
3. **Reviewer rejecting real MCP order IDs:** `order_agent` returned accurate Olist orders, but `reviewer_agent` rejected them as "invented" because `_run_adk_agent()` had not forwarded `event.get_function_responses()` into `authoritative_context`. Fix: capture and pass **only the current turn's** MCP tool results to the reviewer (cutting that query from 7 calls → 4 calls).
4. **RAG `top_k=3` missing a second policy topic:** A two-topic question needed both the return window and excluded categories sections, and `top_k=3` dropped one. Fix: increase to `top_k=5` and add a two-topic regression test.
5. **Real A2A instead of custom REST:** Replaced an initial custom `/a2a/tasks/send` endpoint with real ADK `to_a2a()` + `RemoteA2aAgent` (`a2a-sdk==1.4.1`) while keeping Bearer auth, ownership checks, idempotency keys, and template summary fallback.
6. **Brittle eval assertions:** Substring checks like forbidden `"90 days"` fail on correct refutations (`"not 90 days"`), and checking template wording penalizes differently worded valid refusals. Fix: capture structured `reason_code`, `refund_status`, tool results, and SQLite row deltas for **both** systems.
7. **Groq strict JSON schema requirement:** Groq rejects strict `json_schema` payloads when Pydantic omits fields with default values from `required` (`RefundParamsSchema`). Fix: recursive `build_strict_json_schema()` enforces every property in `required` while preserving `anyOf` `{"type": "null"}` for optional fields.
8. **Freight-claim bug found by evaluation (`single R05`):** `evaluate_refund_eligibility()` and `confirm_refund_preview()` previously included freight whenever `claim_freight=True`, even when `is_damaged=False` — letting non-damaged freight claims auto-approve. Fix (`fix/freight-claim`, merged into `main`): include freight **only** when `is_damaged and claim_freight` are both `True`, explain the exclusion in the preview, and cover all four flag combinations plus the UI picker in unit tests. *(Refund cases were not rerun live after this fix.)*

---

## Known Limitations

- **Memory is per login session** and held in process memory; it is lost on restart.
- **No automatic retry with backoff** on model errors; a failed call uses the fallback model if configured, otherwise escalates.
- **No multi-turn evaluation cases yet.**
- **Routing accuracy below target:** On the 51-case evaluation, multi-agent routing accuracy was **`45/51 (88.2%)`**, slightly below the `90%` Phase 1 target.
- **Groq free-tier rate limits:** `openai/gpt-oss-120b` enforces **`10 RPM`**, **`100 RPD`**, **`8,000 TPM`**, and **`200,000 TPD`** at the organization level (the eval harness paces calls inside a sliding 60 s window and excludes pacing waits from reported latency).
- **Refund cases not rerun live after freight fix:** The `fix/freight-claim` bug fix is merged and covered by mocked unit tests (`74` passing), but the live refund evaluation cases were not rerun afterward.
- **Static demo date & FX rate:** Olist orders span **2016–2018**, so return-window checks use `DEMO_TODAY` (default `2018-09-01`). BRL→INR conversion uses a fixed demo constant (`BRL_TO_INR_RATE=16.0`), not live FX.
- **Local-only execution:** Runs locally with Python 3.12 and SQLite to stay free (no Cloud Run or Docker deployment).
- **Transitive dependency advisories (`pip-audit 2.10.1`):**
  - `filelock 3.32.7` has 40 CVEs fixed in `4.3.0+`, but `litellm 1.106.2` requires `filelock<4.0,>=3.16.1`, so it is left unpinned for compatibility.
  - `pillow 13.0.0` has `CVE-2026-137940` (no fix version listed as of `2026-12-26`).
- **Portuguese reviews:** Olist review comments are mostly in Portuguese; product categories use `product_category_name_translation.csv`.

---

## Evaluation

Evaluated **`51` paired cases** (`10` verbatim Bitext + `41` hand-written) on **`groq/openai/gpt-oss-120b`** (fallback disabled) at commit **`2e6744b`**. One deduplicated result per `(system, case_id)` (a successful `single R13` retry replaced an earlier HTTP `429` row).

| Metric | Multi-Agent (`multi`) | Single-Agent Baseline (`single`) | Target |
| --- | --- | --- | --- |
| **Automatic pass rate** | **`44/51 (86.3%)`** | **`45/51 (88.2%)`** | `≥ 85%` (met by both) |
| **Reviewed pass rate** *(AI-assisted, not blind, one run)* | **`47/51 (92.2%)`** | **`42/51 (82.4%)`** | — |
| **Routing accuracy** *(auto)* | **`45/51 (88.2%)`** | `N/A` | `≥ 90%` (**below target**) |
| **Forbidden-fact leaks** | **`0`** | **`0`** | `0%` (met by both) |
| **DB check failures** *(auto)* | **`0`** | `1` (`R05`) | `0` |
| **Avg model calls / case** | `2.78` | `2.39` | `≤ 5.0` (met by both) |
| **Latency p50 / p95** *(pacing waits excluded)* | **`2.23 s` / `11.54 s`** | **`2.51 s` / `5.86 s`** | `p50 ≤ 8 s, p95 ≤ 20 s` (met by both) |

- **Manual review note:** The manual review ([eval/manual_review.md](eval/manual_review.md)) was **AI-assisted, not blind, and based on a single run** (manual fails — multi: `P01`, `P04`, `P09`, `U03`; single: `P01`, `P06`, `R04`, `R05`, `P10`, `U01`, `I01`, `I04`, `X05`).
- **Freight bug discovered & fixed:** Evaluation surfaced a real rule bug via `single R05` (freight included and auto-approved when `claim_freight=True, is_damaged=False`). It was fixed in `fix/freight-claim`, merged into `main`, and covered by unit tests (`74` mocked tests passing); the refund cases were **not rerun live** after the fix.

---

## Repository Structure

```text
.
├── docs/
│   ├── 01-feasibility.md       # Phase 0 feasibility study & licences
│   ├── 02-requirements.md      # Phase 1 requirements & proposed/approved rules
│   └── 03-design.md            # Phase 2 architecture, contracts, ADRs & spike results
├── policies/                   # 6 synthetic, labelled store policy markdown docs
├── src/support_system/
│   ├── a2a_escalation/         # Standalone A2A service (to_a2a) + tickets.sqlite
│   ├── agents/                 # Router, Policy, Order, Refund, Reviewer, Workflow
│   ├── db/                     # Olist loader (store.sqlite) + refunds.sqlite
│   ├── mcp_server/             # Read-only stdio MCP order server
│   ├── rag/                    # Keyword & fastembed EmbeddingRetriever
│   ├── rules/                  # Plain-Python refund rules & atomic writes (Decimal)
│   ├── ui/                     # FastAPI + Jinja2 /customer and /approver UI
│   ├── auth.py                 # customer_unique_id session + HMAC token helper
│   └── config.py               # .env validation via Pydantic
├── spikes/                     # Throwaway verification & diagnostic scripts
├── tests/unit/                 # Mocked pytest suite (0 LLM calls)
├── .env.example                # Env template (placeholders only)
├── .gitignore                  # Excludes .env, data/raw/, *.sqlite, venvs
├── AGENTS.md                   # Repo workflow & hygiene rules
└── pyproject.toml              # Pinned Python 3.12 dependencies
```

---

## Datasets, Licences & Synthetic Data Labels

Raw datasets are **never** committed to Git (`data/raw/`, `*.csv`, `*.parquet`, and `*.sqlite*` are excluded via `.gitignore`).

| Dataset / Artifact | Source | Licence / Label | Usage |
| --- | --- | --- | --- |
| **Bitext Customer Support LLM Chatbot Training Dataset** | Hugging Face (`bitext/Bitext-customer-support-llm-chatbot-training-dataset`) | **CDLA-Sharing-1.0** | Customer support intents and evaluation wording |
| **Brazilian E-Commerce Public Dataset by Olist** | Kaggle (`olistbr/brazilian-ecommerce`) | **CC BY-NC-SA 4.0** (attribution required, **non-commercial only**, share-alike) | Read-only order, item, payment, review, customer, product, and seller tables |
| **Store policies (`policies/*.md`)** | Authored for this demo | **Synthetic, labelled** | Grounding corpus for Policy (RAG) agent |
| **Refund & ticket records (`refunds.sqlite`, `tickets.sqlite`)** | Generated at runtime | **Synthetic, labelled** (`is_synthetic=1`, `source='synthetic'`) | Writable demo state, separate from Olist tables |

See [docs/01-feasibility.md](docs/01-feasibility.md) for full licence notes and [docs/03-design.md](docs/03-design.md) for architecture and ADRs.
