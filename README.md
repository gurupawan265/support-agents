# Multi-Agent Customer Support System

A portfolio multi-agent customer support system for a fictional e-commerce store, built with **Python 3.12**, **Google ADK 2.x**, **LiteLLM**, **OpenRouter `:free` models**, **MCP**, and **A2A**. All deterministic business logic (refund eligibility, currency conversion, access control, atomic writes) lives in plain Python — the LLM handles intent classification, grounded drafting, parameter extraction, and concise case summaries.

> **Status:** Phase 3 (Build) complete and merged to `main`. Phase 4 (Evaluation) harness is on branch `feat/evaluation` (live pilot **pending** free-tier quota). Runs **locally** (Docker planned as an optional Phase 5 local container; Cloud Run removed to stay free).

---

## Problem

Single-prompt support chatbots frequently hallucinate order details, invent store policies, skip approval thresholds, or leak another customer's data. This project demonstrates how to separate **language understanding** from **deterministic enforcement** in a zero-cost portfolio stack:

- Ground order lookups in a **read-only MCP server** scoped out-of-band to the logged-in customer.
- Ground policy answers in **local RAG** over synthetic, labelled policy documents with section citations.
- Enforce every refund rule in **plain Python (`Decimal`)** with a configurable demo reference date (`DEMO_TODAY`) and atomic SQLite transactions.
- Pause high-value (`> INR 5,000` cumulative) and exception refunds for **human approval** via a separate authenticated UI.
- Escalate complaints, appeals, and unanswerable queries to a standalone **A2A** service that owns `tickets.sqlite`.

---

## Key Features

- **Customer & Approver Web UI (`FastAPI` + `Jinja2`, `autoescape=True`):**
  - `/customer`: simulated `customer_unique_id` login, chat, order/item refund picker (skips LLM extraction, 0 model calls), one-time **Confirm** button, visible `DEMO_TODAY` / synthetic labels, and appeal escalation button.
  - `/approver`: separate PBKDF2-authenticated login, pending refund queue, **Approve**, **Approve without freight**, and **Reject** (with required reason).
  - **`UI_MOCK_MODE=1`:** run and test the entire UI locally with zero API calls (clearly labelled on screen).
- **Six Specialized Flows / Agents:**
  1. **Router** (`router_agent`) — strict JSON intent classification (`policy`, `order`, `refund`, `escalate`, `appeal`).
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

    Router -.->|"LiteLLM"| OR["OpenRouter :free\nnemotron-3.5-super-vl:free"]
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
- Free **OpenRouter** API key from https://openrouter.ai/keys (opt out of free-model training in OpenRouter privacy settings before sending live requests)
- Raw datasets downloaded locally into `data/raw/` (git-ignored):
  - **Olist** Brazilian E-Commerce CSVs from Kaggle (`olistbr/brazilian-ecommerce`)
  - **Bitext** Customer Support CSV from Hugging Face (`bitext/Bitext-customer-support-llm-chatbot-training-dataset`)

### Option A — Local Virtual Environment (Available Now)

1. **Create `.env` from template** (never commit `.env`):
   ```powershell
   Copy-Item .env.example .env
   ```
   Fill in `OPENROUTER_API_KEY` (and `INTERNAL_S2S_TOKEN` for live A2A).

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

6. **Run with live OpenRouter + standalone A2A Escalation service (2 terminals):**
   ```powershell
   # Terminal 1 — A2A Escalation Service (port 8001)
   python -m support_system.a2a_escalation.server

   # Terminal 2 — Web UI (port 8000)
   $env:UI_MOCK_MODE="0"
   python -m support_system.ui.app
   ```

### Option B — Local Docker (Optional, Planned for Phase 5)
> This project runs **locally** to stay free (no Cloud Run deployment). A `Dockerfile` is **not yet in the repository** (optional Phase 5 task: `python:3.12-slim` with the `fastembed` `BAAI/bge-small-en-v1.5` model baked in at build time so it is not downloaded on container startup).

---

## Key Design Decisions & Lessons from Real Bugs

### Major Design Decisions
- **Plain Python for money & rules (`Decimal`):** Refund eligibility, 30-day return window (`DEMO_TODAY`), BRL→INR conversion (`BRL_TO_INR_RATE`), cumulative `INR 5,000` threshold, and `BEGIN IMMEDIATE` atomic confirm writes are never delegated to the LLM.
- **No identity parameters in LLM tool schemas:** `customer_unique_id` is resolved out-of-band in Python and injected into the stdio MCP server process.
- **Fixed deterministic templates for refunds & escalations (ADR-11):** Eliminates explainer/reviewer LLM calls on refund previews/confirmations/tickets, guarantees exact numbers, and prevents leaking internal `ESC-*` trigger codes to customers.
- **Separate SQLite DB ownership:** Olist data is read-only (`store.sqlite`); the main app owns `refunds.sqlite`; the standalone A2A Escalation service owns `tickets.sqlite`.
- **Single FastAPI UI host (ADR-12):** One server hosts `/customer` and `/approver` with PBKDF2 auth, CSRF tokens, Jinja2 autoescaping, and `UI_MOCK_MODE`.
- **Pinned primary model:** `openrouter/nvidia/nemotron-3.5-super-vl:free` — **5/5** tool-calling spike pass (`spikes/test_openrouter_tools.py`, recorded in [docs/03-design.md §11](docs/03-design.md): `3.29 s`, `2.18 s`, `3.00 s`, `1.87 s`, `4.40 s`; avg `2.95 s`, 0 errors / 0 HTTP 429s); `openrouter/openrouter/free` is fallback only (and disabled during Phase 4 evaluation).

### What I Learned from Real Bugs
1. **Dependency pin conflicts:** `google-adk[extensions]==2.17.1` conflicted with `litellm==1.115.1` (required `<1.106.3`), and `litellm==1.106.2` needed `mcp` installed explicitly. Fix: pin `google-adk==2.17.1`, `litellm==1.106.2`, and `mcp==2.4.1` together (avoiding compromised `litellm` `1.82.7`/`1.82.8`).
2. **Reasoning prose breaking JSON parsing:** Free reasoning models emitted prose alongside JSON. Fix: pass OpenRouter `response_format` (`json_schema`, `strict: true`), `reasoning: {"effort": "low"}`, `include_reasoning: false`, ignore `thought` parts, and parse with strict Pydantic (`extra="forbid"`) — never scrape `{...}` substrings from text.
3. **Reviewer rejecting real MCP order IDs:** `order_agent` returned accurate Olist orders, but `reviewer_agent` rejected them as "invented" because `_run_adk_agent()` had not forwarded `event.get_function_responses()` into `authoritative_context`. Fix: capture and pass **only the current turn's** MCP tool results to the reviewer (cutting that query from 7 calls → 4 calls).
4. **RAG `top_k=3` missing a second policy topic:** A two-topic question needed both the return window and excluded categories sections, and `top_k=3` dropped one. Fix: increase to `top_k=5` and add a two-topic regression test.
5. **Real A2A instead of custom REST:** Replaced an initial custom `/a2a/tasks/send` endpoint with real ADK `to_a2a()` + `RemoteA2aAgent` (`a2a-sdk==1.4.1`) while keeping Bearer auth, ownership checks, idempotency keys, and template summary fallback.
6. **Brittle eval assertions (Phase 4 branch `feat/evaluation`):** Substring checks like forbidden `"90 days"` fail on correct refutations (`"not 90 days"`), and checking template wording penalizes differently worded valid refusals. Fix: capture structured `reason_code`, `refund_status`, tool results, and SQLite row deltas for **both** systems.

---

## Known Limitations

- **Free-tier latency exceeds target:** Requirements target `p50 ≤ 8 s, p95 ≤ 20 s` (kept unchanged). Measured Phase 3 timings on `openrouter/nvidia/nemotron-3.5-super-vl:free` were:
  - Order query (`4` calls): **`28.15 s`** (`router` `10.070 s`, `order` + stdio MCP spawn `9.624 s`, `reviewer` `8.454 s`).
  - Policy query (`3` calls, **`top_k=5`**, passed): **`20.51 s`**.
  - Earlier policy query (`2` calls, before `top_k=5`, abstained on missing chunk): **`15.76 s`** (`router` `2.363 s`, `policy` `11.952 s` incl. `~1.4 s` local embedding lookup).
- **OpenRouter `:free` quota:** **20 RPM** and **50 RPD** for accounts with `< $10` lifetime credits (**1,000 RPD** once `≥ $10` lifetime credits are purchased). Failed requests count toward the daily cap.
- **Static demo date & FX rate:** Olist orders span **2016–2018**, so return-window checks use `DEMO_TODAY` (default `2018-09-01`). BRL→INR conversion uses a fixed demo constant (`BRL_TO_INR_RATE=16.0`), not live FX.
- **Local-only execution (no Cloud Run):** Cloud Run deployment was removed from scope so the project stays free; an optional local `Dockerfile` is planned for Phase 5.
- **Unfixed transitive dependency advisory:** `pip-audit 2.10.1` flags **`pillow 13.0.0`** with **`CVE-2026-137940`** (no fix version listed as of `2026-12-26`).
- **Portuguese reviews:** Olist review comments are mostly in Portuguese; product categories use `product_category_name_translation.csv`.

---

## Evaluation

> **Status: Pending** — no live benchmark numbers are reported yet.

The Phase 4 evaluation harness, fair single-agent baseline (same pinned model with fallback disabled, same MCP/RAG/Python rules/A2A tools), and **51-case benchmark** (10 verbatim Bitext instructions + 41 hand-written cases) live on branch **`feat/evaluation`**. Live pilot execution is waiting for OpenRouter daily free-tier quota headroom.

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
