# 01 — Feasibility Study (Phase 0)

- **Project:** Multi-Agent Customer Support System (Fictional E-Commerce Store)
- **Repository:** `https://github.com/gurupawan265/support-agents`
- **Stack:** Python 3.12, Google ADK 2.x, LiteLLM, OpenRouter (`:free` models), MCP, A2A, Docker, Cloud Run
- **Date:** 2026-12-25
- **Status:** Draft — Pending Phase 0 Review

---

## 1. Problem Statement

E-commerce customer support teams handle high volumes of repetitive inquiries—order status checks, shipping address updates, payment issues, cancellation rules, invoices, and refund tracking—alongside complex complaints that require human judgment. Single-prompt chatbots often hallucinate order data, misapply policies, or fail to escalate appropriately.

As a portfolio project, this repository will demonstrate how to design, build, test, and evaluate a **multi-agent customer support system** that routes inquiries to specialized agents, grounds factual responses in structured order/product data via read-only tools, enforces policy guardrails, and escalates edge cases—while following a disciplined SDLC and operating at zero (or near-zero) API cost.

## 2. Objectives

1. **Multi-agent orchestration:** Implement a working Google ADK 2.x graph-based workflow with six specialized agents: **Router**, **Policy (RAG)**, **Order**, **Refund workflow**, **Reviewer**, and an **Escalation** agent exposed over **A2A**.
2. **MCP-backed read-only order access:** Expose the Olist-derived order database through an **MCP** server as strictly read-only tools for order, item, payment, delivery, and product lookups.
3. **Deterministic business rules & human-in-the-loop:** Implement all refund eligibility checks in **plain Python** (never LLM decisions) using a configurable `DEMO_TODAY` reference date (since Olist orders span **2016–2018**), pause refunds **above INR 5,000** for **human approval**, and convert Olist's **BRL** amounts to **INR** using a documented static rate.
4. **Data separation, labelling & session isolation:** Keep Olist tables strictly **read-only**, store **refunds** and **tickets** in separate **writable** tables labelled **synthetic**, and enforce a simulated-login session `customer_id` so tools only return or modify records belonging to that customer.
5. **Evaluation & cost efficiency:** Use Bitext intents/utterances and Olist scenarios to benchmark the multi-agent system against a **single-agent baseline** on **task success**, **routing accuracy**, **latency**, and **model calls per query**, while running on OpenRouter `:free` models via LiteLLM.
6. **Cloud-ready delivery & portfolio quality:** Containerize with **Docker** and deploy a demo target to **Cloud Run**, following SDLC phases 0–6 with conventional commits, branch-per-feature workflow, and zero committed secrets or raw datasets.

## 3. Scope and Out-of-Scope

### In Scope (MVP)
- **Six agents:**
  1. **Router** agent (intent classification and delegation).
  2. **Policy (RAG)** agent grounded in **synthetic, labelled** store policy documents.
  3. **Order** agent querying read-only Olist data via an **MCP** server.
  4. **Refund workflow** agent enforcing **plain Python eligibility rules** (window, order status, prior refund check) and pausing for **human approval** when the converted refund amount exceeds **INR 5,000**.
  5. **Reviewer** agent validating tone, grounding, policy compliance, and rule adherence before responding to the user.
  6. **Escalation** agent exposed as a separate service over **A2A** (Agent2Agent protocol) for complaints, edge cases, and unresolved queries.
- **Data layer:**
  - Read-only SQLite tables loaded from Olist CSVs (never modified at runtime).
  - Separate writable tables (`refunds`, `tickets`) for **synthetic, explicitly labelled** records (e.g., `is_synthetic = true` / `source = 'synthetic'`).
  - Documented **BRL → INR** conversion (`BRL_TO_INR_RATE`, static demo rate in config — not live FX) so every Olist BRL order/item/payment amount maps deterministically to the **INR 5,000** human-approval threshold.
  - Configurable **`DEMO_TODAY`** reference date (`.env`) so return-window eligibility checks work reproducibly against **2016–2018** Olist orders.
- **Security (session-scoped access):** A simulated login sets `customer_id` in the session; every MCP/order, refund, and ticket tool validates and enforces access to that `customer_id`'s data only (cross-customer lookups are rejected).
- **Bitext dataset:** Used for intent taxonomy, sample queries, and automated evaluation (not model fine-tuning).
- **Testing & evaluation:** Unit tests (plain Python eligibility rules, BRL→INR conversion, `DEMO_TODAY` window logic, `customer_id` isolation, MCP read-only enforcement), integration/A2A tests, and an eval harness comparing the multi-agent system against a **single-agent baseline** on **task success**, **routing accuracy**, **latency**, and **model calls per query**.
- **Deployment:** **Docker** image(s) and **Cloud Run** deployment (demo/staging scale-to-zero).
- **SDLC documentation:** Planning (0), Requirements (1), Design (2), Build (3), Testing (4), Deployment (5), Maintenance (6).

### Out of Scope
- Real payment processing, live carrier APIs, or real bank/UPI refunds.
- Live foreign-exchange (FX) API integration (conversion uses a fixed, configurable `BRL_TO_INR_RATE` solely for deterministic demo evaluation).
- Mutating any Olist order, customer, payment, or product record.
- Fine-tuning or training custom LLMs.
- Production-grade 24/7 SLA, multi-tenant RBAC, or real customer PII.
- Redistributing raw datasets inside the git repository.

## 4. Technical Feasibility

| Area | Assessment | Notes / Verification Status |
| --- | --- | --- |
| **Google ADK 2.x (Python)** | **Feasible** | ADK 2.0+ introduces graph-based workflows (`WorkflowRuntime` nodes and structured `Event` objects) and requires **Python 3.11+**. Supports model-agnostic usage via `google.adk.models.lite_llm.LiteLlm`. |
| **LiteLLM + OpenRouter** | **Feasible** | LiteLLM supports OpenRouter natively with the `openrouter/<provider>/<model>` prefix and `OPENROUTER_API_KEY` env var. Pin `litellm>=1.84` (ADK 2.x avoids compromised versions `1.82.7`/`1.82.8`). |
| **Tool calling on `:free` models** | **Unverified** | Support and reliability of structured tool/function calling varies by OpenRouter `:free` model and hosting provider. Must be benchmarked on a shortlist of active `:free` models in Phase 1 before locking the default model. |
| **MCP (Order DB)** | **Feasible** | Order database is wrapped behind an MCP server exposing strictly read-only tools. Separate writable tables (`refunds`, `tickets`) are written only by the Refund workflow / Escalation paths. |
| **A2A (Escalation agent)** | **Feasible** | Escalation agent is exposed over **A2A** (Agent2Agent protocol) and consumed by the Router/workflow as a remote agent. Exact ADK 2.x A2A package API & Cloud Run service-to-service wiring are **[Unverified]** until Phase 2 Design spike. |
| **Deterministic eligibility rules** | **Feasible** | All refund eligibility checks (return window evaluated against configurable `DEMO_TODAY`, delivery status, duplicate refund check, `amount_inr > 5000` human-approval gate) live in plain Python modules with 100% unit-test coverage — zero LLM decisions for eligibility. |
| **Session-scoped access control** | **Feasible** | Simulated login binds `customer_id` into session state; tools take `customer_id` from trusted session context (not arbitrary LLM-provided IDs) and filter all SQL queries to that customer only. |
| **BRL → INR mapping** | **Feasible** | Olist prices/payments are in **BRL**. A configurable static conversion rate (`BRL_TO_INR_RATE`, default placeholder `16.0`, **not live FX**) converts amounts to INR for the **INR 5,000** approval threshold (`amount_brl * BRL_TO_INR_RATE > 5000`). Both raw BRL and converted INR + the rate used are stored on synthetic refund records. `[Unverified]` Check current live BRL→INR rate before finalizing the demo constant if realism is desired. |
| **Policy RAG** | **Feasible** | Small corpus of **synthetic, labelled** store policy markdown docs (returns, refunds, cancellations, shipping) indexed locally (lightweight vector store or SQLite FTS/embeddings). Exact embedding model/cost choice deferred to Phase 2 Design. |
| **Local Python environment (target: Python 3.12)** | **Action needed** | Local machine currently has **Python 3.14.0**, **3.11**, and **3.10** via `py -0p`; **Python 3.12 is not installed** (and `winget` is not on `PATH`). Install Python 3.12 before Phase 3 Build so Docker (`python:3.12-slim`), local dev, and dependency wheels stay aligned. |
| **Deployment (Docker, Cloud Run)** | **Feasible** | Containerize with `python:3.12-slim` and deploy to Google Cloud Run (scale-to-zero). Note: Cloud Run filesystem is ephemeral — SQLite writable tables (`refunds`, `tickets`) will reset on cold-start/redeploy unless backed by external storage (acceptable for a demo; document clearly in Phase 5). |
| **Local data storage** | **Feasible** | Combined raw datasets are small (~19 MB + ~45 MB compressed). Olist tables are loaded read-only into SQLite; `refunds` and `tickets` live in separate writable tables with explicit synthetic labels. |
| **Olist language mix** | **Manageable** | Olist review comments are predominantly in **Portuguese**, while `product_category_name_translation.csv` maps 71 categories to English. MVP can treat text reviews as optional or translate/summarize a sample as needed. |

**Technical verdict:** Feasible, with three Phase 1–2 validation gates: (1) install **Python 3.12** locally and verify `google-adk[extensions]` (2.x) + `litellm>=1.84`, (2) benchmark structured tool calling on at least two active OpenRouter `:free` models, and (3) confirm ADK 2.x MCP client/server and A2A server/client APIs.

## 5. Economic Feasibility

| Item | Estimated Cost | Source / Basis |
| --- | --- | --- |
| Google ADK 2.x & LiteLLM | **$0** | Open-source Python packages |
| Bitext & Olist datasets | **$0** | Publicly downloadable (see Section 7 for licenses) |
| GitHub repository hosting | **$0** | Public/standard GitHub account |
| OpenRouter `:free` models | **$0** | Models ending in `:free` have $0 token cost |
| Cloud Run demo hosting | **$0 (free tier)** | Google Cloud Run free tier covers low-traffic scale-to-zero portfolio demos; `[Unverified]` exact current free-tier quota & billing-account requirement must be checked on Google Cloud pricing docs before Phase 5 Deployment. |
| Optional contingency credit | **$0–$10 (one-time)** | Purchasing ≥$10 lifetime credits on OpenRouter permanently raises the free-model daily cap from **50 RPD to 1,000 RPD** |

### Verified OpenRouter Free-Tier Limits
From OpenRouter's official documentation/FAQ:
- **Requests per minute (RPM):** **20 RPM** across free accounts.
- **Requests per day (RPD):**
  - **50 RPD** if lifetime credits purchased < $10.
  - **1,000 RPD** once at least **$10** in total lifetime credits have been purchased.
- **Important details:** Failed requests count toward the daily limit. Exceeding limits returns **HTTP 429 Too Many Requests**. Additional API keys or accounts do not bypass global capacity limits.
- **Impact on multi-agent design:** A single user turn with 2–3 agent/tool LLM calls consumes multiple requests. On 50 RPD, only ~15–25 multi-agent turns/day fit comfortably. Evaluation runs must be batched carefully, responses cached during prompt iteration, or the optional $10 lifetime credit unlocked.

**Economic verdict:** Strongly feasible at **$0** for planning and core development; a small one-time **$10** credit is an optional accelerator if 50 RPD bottlenecks Phase 4 evaluation.

## 6. Operational Feasibility

- **Developer workflow:** Single-developer portfolio project managed via git (`git 2.53.0.windows.1` installed), feature branches, small conventional commits, and rules codified in [AGENTS.md](../AGENTS.md).
- **Reproducibility:** Environment variables documented in `.env.example`; dependencies to be locked in `pyproject.toml`/requirements in Phase 1; ingestion scripts will recreate `data/processed/store.sqlite` deterministically from `data/raw/`.
- **Observability & debugging:** Standard Python logging plus ADK event inspection (and optional LiteLLM logging) to trace routing, tool calls, and token/request usage so daily quotas are respected.
- **Maintenance:** No 24/7 uptime, on-call rotation, or live customer support SLA is required.

**Operational verdict:** Feasible for a part-time solo developer.

## 7. Legal Feasibility (Datasets & Model Policies)

### 7.1 Bitext Customer Support LLM Chatbot Training Dataset (Hugging Face)
- **Official source:** `bitext/Bitext-customer-support-llm-chatbot-training-dataset` on Hugging Face
- **Verified license:** **CDLA-Sharing-1.0** (Community Data License Agreement – Sharing, Version 1.0)
- **Key verified terms:**
  - Permits use, analysis, modification, and combining with other data—including **commercial use**.
  - **Copyleft obligation:** If you modify or add to the dataset ("Enhanced Data") and redistribute/publish it, you must license those modifications under CDLA-Sharing-1.0 and pass along the license without extra restrictions.
  - Analytical outputs / results / trained models generally do not trigger the data-sharing requirement.
- **Verified dataset profile:**
  - **Rows:** 26,872 question/answer pairs
  - **Format & size:** CSV / Parquet (`Bitext_Sample_Customer_Support_Training_Dataset_27K_responses-v11.csv` is ~19.2 MB)
  - **Columns:** `instruction`, `response` (includes placeholders like `{{Order Number}}`), `category`, `intent`, `flags`
  - **Structure:** 27 intents across 10 high-level categories
- **Unverified items:**
  - `[Unverified]` Exact exhaustive list of all 27 intent names (only a subset was confirmed in public summaries). Inspect the dataset card/file during Phase 2 ingestion.
  - `[Unverified]` Any Hugging Face gated-access or per-account download limits beyond standard platform rate limits.

### 7.2 Brazilian E-Commerce Public Dataset by Olist (Kaggle)
- **Official source:** `olistbr/brazilian-ecommerce` on Kaggle
- **Verified license:** **CC BY-NC-SA 4.0** (Creative Commons Attribution-NonCommercial-ShareAlike 4.0 International)
- **Key verified terms:**
  - **BY (Attribution):** Credit Olist, link to the license, and indicate if changes were made.
  - **NC (NonCommercial):** **Commercial use is prohibited.** This portfolio project must remain non-commercial/educational; do not monetize or deploy it as a commercial product using Olist data.
  - **SA (ShareAlike):** Any redistributed derivative/adapted dataset must be licensed under CC BY-NC-SA 4.0.
- **Verified dataset profile:**
  - **Size:** ~45 MB compressed archive (larger when extracted to CSV)
  - **Scope:** ~99,441 orders from 2016–2018 across **9 relational CSV files**:
    - `olist_orders_dataset.csv` (~99,441 rows)
    - `olist_order_items_dataset.csv` (~112,650 rows)
    - `olist_order_reviews_dataset.csv` (~99,224 rows)
    - `olist_customers_dataset.csv` (~99,441 rows)
    - `olist_products_dataset.csv` (~32,951 rows)
    - `olist_sellers_dataset.csv` (~3,095 rows)
    - `olist_order_payments_dataset.csv` (~103,886 rows)
    - `olist_geolocation_dataset.csv` (~1,000,163 rows)
    - `product_category_name_translation.csv` (71 rows)
- **Unverified items:**
  - `[Unverified]` Whether Kaggle's dataset page includes any supplementary terms, disclaimers, or updated archive file sizes beyond CC BY-NC-SA 4.0.
  - `[Unverified]` Exact current Kaggle CLI download/API rate limits.

### 7.3 OpenRouter Data Privacy & Logging Policies
From OpenRouter's official privacy/data policy docs:
- OpenRouter does **not** store prompt/response text by default (metadata only: tokens, latency, status).
- Prompt logging and OpenRouter product-improvement use are opt-in settings.
- **All** requests undergo in-flight CSAM safety screening (flagged content may be retained for legal compliance).
- Third-party model providers have separate retention/training policies. OpenRouter provides **separate account toggles for paid vs. free models** to opt out of providers that train on inputs.
- **Mitigation:** Configure OpenRouter privacy settings to opt out of training for free models before sending requests, and never send real customer PII (only public/synthetic/fictional data).

### 7.4 Repository Hygiene
- Neither raw dataset is committed to Git (`data/raw/`, `*.csv`, `*.parquet`, `*.sqlite*` are excluded in `.gitignore`).
- Attribution to both sources is included in `README.md`.

**Legal verdict:** Feasible for a **non-commercial portfolio project** with proper attribution, no raw data redistribution in Git, and OpenRouter training opt-out enabled.

## 8. Schedule Feasibility (6 Weeks, Part-Time)

Assumed capacity: **~8–12 hours/week** (48–72 hours total). All 7 SDLC phases fit into 6 weeks:

| Week | SDLC Phase(s) | Planned Deliverables | Exit Criteria |
| --- | --- | --- | --- |
| **Week 1** | **Phase 0 — Planning** | `README.md`, `.gitignore`, `.env.example`, `AGENTS.md`, `docs/01-feasibility.md` | User review approved; initial commit pushed to GitHub |
| **Week 1–2** | **Phase 1 — Requirements** | Functional/non-functional requirements, **synthetic (labelled)** store policy docs, plain Python refund eligibility spec (`> INR 5,000` human approval, BRL→INR rule, `DEMO_TODAY` reference date), simulated-login `customer_id` access rule, eval criteria (incl. single-agent baseline), Python 3.12 installed | Requirements signed off; Python 3.12 venv ready |
| **Week 2** | **Phase 2 — Design** | ADK 2.x workflow graph (Router, Policy RAG, Order, Refund, Reviewer, A2A Escalation), MCP order-DB contracts (session-scoped `customer_id`), A2A card/endpoint spec, SQLite schema (read-only Olist vs. writable `refunds`/`tickets`), OpenRouter `:free` tool-calling spike | Design doc approved; two `:free` models verified |
| **Week 3–4** | **Phase 3 — Build** | Olist read-only loader + writable `refunds`/`tickets` tables, MCP order server (scoped to session `customer_id`), plain Python eligibility module (`DEMO_TODAY` + BRL→INR), Policy RAG index, all 6 agents (Escalation over A2A), LiteLLM wrapper with retry/fallback & human-approval pause | End-to-end conversations run locally across all core flows |
| **Week 5** | **Phase 4 — Testing** | Unit tests (Python eligibility, `DEMO_TODAY`, BRL→INR, `customer_id` isolation, read-only DB guard), MCP & A2A integration tests, eval suite comparing multi-agent vs. **single-agent baseline** (task success, routing accuracy, latency, model calls/query; respecting 20 RPM / RPD caps), prompt & Reviewer tuning | Tests pass; baseline vs. multi-agent metrics recorded |
| **Week 6** | **Phase 5 — Deployment** | `Dockerfile` (`python:3.12-slim`), Cloud Run deployment (main app + A2A Escalation service or single-container option), smoke tests, secret/env configuration | Live Cloud Run demo verified end-to-end |
| **Week 6** | **Phase 6 — Maintenance** | Ops runbook, quota/error monitoring checklist, dependency audit (`litellm>=1.84`), final README with architecture diagram, retrospective | Clean repo, tagged release, maintenance checklist documented |

**Schedule verdict:** Feasible with disciplined scope control — especially if Cloud Run starts with a single-service or two-service minimal setup and evaluation uses cached/mocked LLM responses for unit tests.

## 9. Risks and Mitigations

| # | Risk | Likelihood | Impact | Mitigation |
| --- | --- | --- | --- | --- |
| R1 | OpenRouter **50 RPD** limit blocks multi-agent testing/eval | High | Medium | Keep agent hops minimal (2–3 max/turn); mock LLM calls in unit tests; batch evals across days; optional $10 lifetime credit unlocks 1,000 RPD. |
| R2 | Free model deprecation, downtime, or weak tool calling | High | High | Abstract model ID via `.env` (`OPENROUTER_MODEL`, `OPENROUTER_FALLBACK_MODEL`); benchmark 2–3 `:free` models in Week 2; handle HTTP 429/5xx with backoff and fallback. |
| R3 | **Python 3.12** not yet installed locally (machine has 3.14, 3.11, 3.10) | High | Low | Install Python 3.12 before Phase 3 Build so local venv matches Docker (`python:3.12-slim`) and avoids Python 3.14 wheel gaps. |
| R4 | Compromised or buggy LiteLLM release | Low | High | Pin `litellm>=1.84` and explicitly avoid compromised versions (`1.82.7`, `1.82.8`). Review dependency updates before upgrading. |
| R5 | LLM hallucinates order statuses, refund eligibility, or policies | Medium | High | Ground orders via read-only **MCP** tools; ground policies via RAG over labelled synthetic docs; enforce **refund eligibility in plain Python** (never LLM decisions); validate outputs with the **Reviewer** agent. |
| R6 | Olist license violation (`CC BY-NC-SA 4.0` NonCommercial) | Low | High | Keep project strictly non-commercial/educational; keep raw data out of Git; include full attribution in `README.md`. |
| R7 | Portuguese text in Olist reviews confuses English-only prompts | Medium | Low | Use `product_category_name_translation.csv` for categories; defer or limit review-text summarization in MVP. |
| R8 | Scope creep across 6 agents, MCP, A2A, Docker & Cloud Run | High | Medium | Freeze MVP contracts in Phase 2 Design; keep Cloud Run ephemeral/scale-to-zero; prioritize working core flows and tests over UI polish. |
| R9 | Accidental commit of `.env` or raw datasets | Low | High | `.gitignore` configured in Phase 0; verify `git status` and staged diff before every commit; follow `AGENTS.md`. |
| R10 | Ephemeral SQLite state resets on Cloud Run cold starts | High | Low | Acceptable for demo; clearly label `refunds`/`tickets` as **synthetic** and document ephemeral persistence in Phase 5 Deployment. |
| R11 | Static `BRL_TO_INR_RATE` diverges from real-world FX | Low | Low | Document conversion rate as a **configurable demo-only constant** (not live FX) and record the rate used alongside each synthetic refund. |
| R12 | Olist orders date from **2016–2018**, so using the system clock rejects all return windows as expired | High | Medium | Use a configurable **`DEMO_TODAY`** reference date in `.env` (default e.g. `2018-09-01`), inject it into plain Python eligibility rules, and display it in demo transcripts so reviewers know it is simulated. |

## 10. Go / No-Go Conclusion

### Decision: **CONDITIONAL GO**

The project is technically, economically, operationally, legally, and schedule-wise feasible as a 6-week part-time portfolio project.

**Conditions to clear before Phase 3 (Build):**
1. Install **Python 3.12** locally and verify `google-adk[extensions]` (2.x) and `litellm>=1.84` install cleanly in a Python 3.12 virtual environment.
2. Confirm at least one (ideally two) currently active OpenRouter `:free` models reliably support structured tool calling through LiteLLM.
3. Confirm ADK 2.x **MCP** and **A2A** APIs and finalize the `BRL_TO_INR_RATE` demo value in Phase 2 Design.
4. Confirm OpenRouter account privacy settings have **training opt-out enabled for free models**.
5. Inspect the Bitext dataset card (full 27-intent list) and Kaggle Olist dataset page directly before downloading into `data/raw/`.
6. Check current Google Cloud Run free-tier quotas and billing requirements before Phase 5 Deployment.
