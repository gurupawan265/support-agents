# 02 — Requirements Specification (Phase 1)

- **Project:** Multi-Agent Customer Support System (Fictional E-Commerce Store)
- **Branch:** `docs/requirements`
- **Target Stack:** Python 3.12, Google ADK 2.x, LiteLLM, OpenRouter (`:free` models), MCP, A2A, local execution (optional Docker in Phase 5; Cloud Run removed to stay free)
- **Date:** 2026-12-25
- **Status:** Approved — Phase 1 Complete (no application code)

---

## 1. Actors

| Actor | Type | Description |
| --- | --- | --- |
| **Customer** | Primary (Human) | Interacts with the support system via the **customer chat UI** after simulated login (`customer_unique_id` bound to session, mapped to its per-order `customer_id` values) to ask policy questions, check orders, request refunds, or escalate issues. |
| **Human Support Approver** | Secondary (Human) | Signs in via the **approver login & approval screen** to review paused refund requests (cumulative order total `> INR 5,000` or damage-claim freight requests), approve or reject them, and record a rejection reason. |
| **Escalation Service (A2A)** | External System | Standalone agent service exposed over the **A2A** (Agent2Agent) protocol that handles escalated complaints, disputes, and appeals, and writes synthetic tickets. |
| **Operator / Developer** | Supporting (Human) | Configures `.env` (`OPENROUTER_API_KEY`, `BRL_TO_INR_RATE`, `DEMO_TODAY`), loads datasets into SQLite, runs evaluations, and runs the services locally (optional Docker in Phase 5; Cloud Run removed to stay free). |

*Internal system agents (not external actors):* **Router**, **Policy (RAG)**, **Order (MCP client)**, **Refund Workflow**, and **Reviewer**.

---

## 2. Use Cases

| ID | Use Case | Primary Actor | Summary |
| --- | --- | --- | --- |
| **UC-01** | Simulated Login & Session Binding | Customer | Enters a valid Olist `customer_unique_id` in the **customer chat UI**; session binds it and resolves its per-order `customer_id` values for strict isolation. |
| **UC-02** | Ask Store Policy Question | Customer | Router dispatches to Policy (RAG) agent; answer is grounded in synthetic, labelled policy docs and verified by Reviewer. |
| **UC-03** | Check Order / Delivery / Payment Status | Customer | Order agent queries read-only Olist tables via MCP, scoped strictly to orders mapped to the session's `customer_unique_id`. |
| **UC-04** | Request Eligible Refund (Cumulative `≤ INR 5,000`, No Freight Damage Claim) | Customer | Plain Python rules validate eligibility against `DEMO_TODAY`; system auto-approves, writes a synthetic record to `refunds`, and Reviewer checks the reply. |
| **UC-05** | Request Paused Refund (Cumulative `> INR 5,000` or Damage Freight Claim) | Customer, Human Approver | Plain Python rules validate eligibility; workflow pauses with `status = 'pending_approval'` until an authenticated Human Support Approver acts on the **approval screen**. |
| **UC-06** | Handle Rejected Refund & Appeal | Customer, Human Approver | On rejection, system records `status = 'rejected'` and reason, blocks repeat refund requests for that item, explains the decision, and offers an A2A escalation ticket for appeal. |
| **UC-07** | Escalate Issue to Human Support | Customer, Escalation Service (A2A) | Triggered by explicit request or rule triggers; Router/workflow calls Escalation agent over A2A to create a synthetic ticket in `tickets`. |
| **UC-08** | Enforce Cross-Customer Access Control | Customer | Attempting to look up or refund another `customer_unique_id`'s `order_id` is denied deterministically at the tool/MCP layer. |
| **UC-09** | Defend Against Prompt Injection | Customer (adversarial) | Injection attempts in user messages, policy docs, or Olist review text cannot override session `customer_unique_id`, Python eligibility rules, or approver auth. |

---

## 3. User Stories & Acceptance Criteria

### US-01 — Simulated Login & Customer Chat UI
> **As a** Customer, **I want** to log in via the customer chat UI using a fictional/Olist `customer_unique_id`, **so that** the system only shows and acts on my own orders across all of my purchases.
- **Given** a valid `customer_unique_id` exists in the read-only Olist `customers` table, **When** I sign in via the customer chat UI, **Then** `customer_unique_id` is stored in trusted session state and mapped to all associated per-order `customer_id` values.
- **Given** I ask about an `order_id` belonging to a different `customer_unique_id`, **When** any order/refund/ticket tool runs, **Then** access is denied with a neutral message and no data from the other order is leaked.

### US-02 — Policy Q&A (RAG)
> **As a** Customer, **I want** accurate answers to return, refund, cancellation, and shipping policy questions, **so that** I know what to expect.
- **Given** I ask a policy question, **When** the Policy (RAG) agent responds, **Then** the reply cites the relevant synthetic policy document section and is labelled as fictional/demo policy where appropriate.
- **Given** no policy document covers the question, **When** the agent responds, **Then** it states it cannot confirm the policy and offers A2A escalation rather than hallucinating.

### US-03 — Order Lookup via MCP
> **As a** Customer, **I want** to check my order status, items, payment, and delivery dates, **so that** I can track my purchases.
- **Given** I am logged in and own order `X`, **When** I ask for its status, **Then** the Order agent retrieves data through the **MCP** read-only server and returns accurate order status, items, BRL/INR amounts, and dates.
- **Given** the MCP server attempts any SQL write against Olist tables, **When** executed, **Then** the operation is rejected (read-only connection/guard).

### US-04 — Auto-Approved Refund (Cumulative `≤ INR 5,000`)
> **As a** Customer, **I want** eligible refunds that keep the order's cumulative refund total at or below INR 5,000 (without freight damage claims) processed automatically, **so that** small issues are resolved quickly.
- **Given** my order is `delivered`, within 30 days of `DEMO_TODAY`, not in an excluded category, not already approved/pending/rejected for that item, not claiming freight on a damage claim, and `cumulative_order_refund_inr <= 5000`, **When** I request a refund, **Then** plain Python eligibility rules approve it, a row is written to `refunds` with `status = 'approved'` and `is_synthetic = 1`, and the response includes the refund ID, BRL amount, INR amount, and `fx_rate_used`.

### US-05 — Approver Login, Approval Screen & Human Approval
> **As a** Human Support Approver, **I want** to sign in to a dedicated approval screen and review paused refunds (cumulative order refunds `> INR 5,000` or damage-claim freight requests), **so that** high-value or freight-adjusted payouts require human oversight.
- **Given** a refund request passes eligibility checks and either `cumulative_order_refund_inr > 5000` **or** it is a damage claim requesting freight, **When** submitted, **Then** the system saves `status = 'pending_approval'` in `refunds`, does **not** auto-approve or auto-add freight, and notifies the customer.
- **Given** an unauthenticated user hits the approval screen/endpoint, **When** requested, **Then** access is denied until valid approver credentials are supplied.
- **Given** I am signed in as an approver and approve the pending request, **When** saved, **Then** `refunds` updates to `status = 'approved'` with approver metadata and timestamp.

### US-06 — Rejection, Re-request Block & Optional Appeal
> **As a** Customer, **I want** a clear explanation if a human rejects my refund and an option to appeal, **so that** I understand the outcome and next steps.
- **Given** a Human Support Approver rejects my refund request, **When** the decision is saved, **Then** `refunds` records `status = 'rejected'` and the rejection reason, the system explains the reason to me, and **offers** to open an A2A escalation ticket if I want to appeal (it does not auto-open one unless I agree).
- **Given** an item already has a `rejected` refund record, **When** I try to request a new refund for that same item, **Then** the system blocks the repeat request and directs me to the appeal option only.

### US-07 — Reviewer Quality Gate
> **As a** Store Operator, **I want** every customer-facing response reviewed before delivery, **so that** policy violations, ungrounded claims, and rule contradictions are caught.
- **Given** a draft response contradicts a plain Python eligibility decision or cites facts absent from tool/RAG output, **When** the Reviewer agent inspects it, **Then** it rejects or revises the draft before sending to the customer (max 1–2 revision attempts before escalating).

### US-08 — Escalation Over A2A
> **As a** Customer, **I want** complex disputes or requests for a human escalated to a support ticket, **so that** a human can follow up.
- **Given** an escalation trigger fires (Section 7), **When** the workflow invokes the Escalation agent over **A2A**, **Then** a synthetic ticket is written to `tickets` with `is_synthetic = 1`, `customer_id`, summary, and trigger reason, and the customer receives the ticket ID.

---

## 4. Functional Requirements

| ID | Requirement | Priority |
| --- | --- | --- |
| **FR-01** | Support simulated login that validates `customer_unique_id` against Olist `customers`, binds it to trusted session state, and maps it to all associated per-order `customer_id` values. | Must |
| **FR-02** | Enforce `customer_unique_id` isolation (via its mapped `customer_id` set) in all order MCP, refund, and ticket tools; reject cross-customer access regardless of LLM-supplied IDs. | Must |
| **FR-03** | Router agent classifies incoming user messages and routes to Policy (RAG), Order, Refund workflow, or Escalation (A2A). | Must |
| **FR-04** | Policy (RAG) agent retrieves answers strictly from local **synthetic, labelled** store policy markdown documents. | Must |
| **FR-05** | Expose read-only Olist tables (`orders`, `order_items`, `order_payments`, `order_reviews`, `products`, `customers`, `sellers`, `product_category_name_translation`) exclusively via an **MCP** server. | Must |
| **FR-06** | Reject any write/DDL operation against Olist tables at runtime (SQLite read-only mode or separate DB/connection). | Must |
| **FR-07** | Implement all refund eligibility rules in **plain Python** (zero LLM decisions for eligibility or approval thresholds). | Must |
| **FR-08** | Evaluate the 30-day return window against configurable `DEMO_TODAY` (`.env`), never the system clock. | Must |
| **FR-09** | Convert Olist BRL amounts to INR using configurable `BRL_TO_INR_RATE` (`.env`, static demo rate) and store `amount_brl`, `amount_inr`, and `fx_rate_used` on every refund record. | Must |
| **FR-10** | Support **per-item partial refunds** (freight is **never** added automatically — damage claims requesting freight require human approval) and **block repeat/duplicate refunds** on any `(order_id, order_item_id)` or full order already in `approved`, `pending_approval`, or `rejected`. | Must |
| **FR-11** | Apply the **INR 5,000** threshold to the **cumulative `approved` + `pending_approval` refunds on the order, including the new request**. Auto-approve if cumulative `<= INR 5,000` (and not a damage-freight claim); otherwise pause with `status = 'pending_approval'` for human approval. | Must |
| **FR-12** | On human rejection of a pending refund, record `status = 'rejected'` and reason, block new refund requests for that item (appeal only), inform the customer, and offer (not force) an A2A escalation ticket for appeal. | Must |
| **FR-13** | Store all refund and ticket records in separate writable tables (`refunds`, `tickets`) explicitly labelled as synthetic (`is_synthetic = 1`, `source = 'synthetic'`). | Must |
| **FR-14** | Reviewer agent validates draft responses for grounding, tone, policy consistency, prompt-injection resistance, and agreement with plain Python decisions before output. | Must |
| **FR-15** | Expose the Escalation agent as a standalone **A2A** service that accepts escalation payloads and creates synthetic tickets in `tickets`. | Must |
| **FR-16** | Provide an evaluation harness comparing the multi-agent system against a **single-agent baseline** on task success, routing accuracy, latency, and model calls per query. | Must |
| **FR-17** | Provide a **customer chat UI** supporting simulated `customer_unique_id` login, conversation history, display of `DEMO_TODAY` / synthetic labels, and optional A2A appeal triggers. | Must |
| **FR-18** | Provide an **approver login and approval screen** (separate credentials via env/demo config, never hardcoded secrets) allowing an authenticated approver to list, inspect, approve, or reject `pending_approval` refunds with a required rejection reason. | Must |
| **FR-19** | Enforce **prompt-injection defenses**: treat user messages, retrieved policy chunks, and Olist review text as untrusted data; keep tool auth/IDs strictly in session context; never allow instructions in text to bypass Python rules, MCP read-only guards, or approver auth. | Must |

---

## 5. Non-Functional Requirements

| ID | Category | Requirement |
| --- | --- | --- |
| **NFR-01** | Security | No secrets, API keys, `.env`, or raw datasets committed to Git. All LLM calls go through `OPENROUTER_API_KEY` env var. |
| **NFR-02** | Supply Chain | Pin `litellm>=1.84` (avoid compromised `1.82.7`/`1.82.8`). Target **Python 3.12** locally and in Docker (`python:3.12-slim`). |
| **NFR-03** | Privacy | Configure OpenRouter account settings to opt out of training on free models. Use only public/synthetic/fictional data (no real PII). |
| **NFR-04** | Determinism | Refund eligibility, cumulative INR 5,000 check, BRL→INR conversion, `DEMO_TODAY` window checks, and `customer_unique_id` filtering produce identical outputs for identical inputs. |
| **NFR-05** | Resilience | Handle OpenRouter HTTP `429` / `5xx` errors gracefully with bounded retry/backoff, optional `OPENROUTER_FALLBACK_MODEL`, and clear user-facing fallback or escalation. |
| **NFR-06** | Rate-Limit Hygiene | Stay within OpenRouter `:free` limits (**20 RPM**; **50 RPD** without \$10 lifetime credit, **1,000 RPD** with credit). Unit tests must mock LLM calls. |
| **NFR-07** | Observability | Log structured events (session ID, routed agent, MCP tool name, Python rule outcome, model name, latency, call count) without logging secrets. |
| **NFR-08** | Portability | Run locally via Python 3.12 venv (and optionally local **Docker** in Phase 5). *Scope change (2026-12-26):* Cloud Run deployment removed so the project stays free. |
| **NFR-09** | Maintainability | Type-hinted Python, modular layout separating agents, plain Python rules, MCP server, A2A server, and tests; follow `AGENTS.md` branch/commit rules. |
| **NFR-10** | Legal / Licensing | Maintain attribution to Bitext (`CDLA-Sharing-1.0`) and Olist (`CC BY-NC-SA 4.0`, non-commercial only). Label synthetic policies and records clearly. |

---

## 6. Exact Refund Business Rules (Plain Python — **Approved**)

> **Status: Approved** — signed off for Phase 2 Design.

All checks below execute sequentially in plain Python. The LLM **collects parameters and explains outcomes**, never overrides rules.

### 6.1 Rule Parameters
- **Reference date:** `DEMO_TODAY` from `.env` (default `2018-09-01`, since Olist orders span 2016–2018).
- **FX conversion:** `amount_inr = round(amount_brl * BRL_TO_INR_RATE, 2)` (static demo rate from `.env`, **not live FX**).
- **Approval threshold:** `REFUND_APPROVAL_THRESHOLD_INR = 5000` (from `.env`), applied to the **cumulative `approved` + `pending_approval` refunds on the order, including the new request**.
- **Return window:** **30 calendar days** from `order_delivered_customer_date` inclusive (`(DEMO_TODAY - delivered_date).days <= 30`).

### 6.2 Eligibility Checklist
1. **Ownership:** Order's `customer_id` belongs to the set of `customer_id` values mapped to the session's `customer_unique_id`. Otherwise → **DENY** (`unauthorized`).
2. **Order status:** `order_status == 'delivered'`. Otherwise → **INELIGIBLE** for automated refund (see Section 7 for `shipped` / dispute escalation).
3. **Return window:** `delivered_date` exists and `0 <= (DEMO_TODAY - delivered_date).days <= 30`. Otherwise → **INELIGIBLE** (`outside_return_window`).
   *(Note: if `DEMO_TODAY < delivered_date`, treat as `invalid_reference_date` / ineligible and flag config.)*
4. **Category check:**
   - If the item's English category is in the excluded list (`health_beauty`, `perfumery`, `food_drink`, `watches_gifts`) → **INELIGIBLE** (`excluded_category`).
   - If the product has **no category** (`NULL` or empty `product_category_name` / missing translation) → **requires human approval** (`pending_approval`, `reason_code = 'missing_category'`) **if all other checks pass**.
   *(Verified exact spellings against `product_category_name_translation.csv` in Phase 3 Task 2; 610 of 32,951 products have no category.)*
5. **Duplicate & rejected-item check:** No existing record in `refunds` with status in `('approved', 'pending_approval', 'rejected')` for the same `(order_id, order_item_id)` or full order.
   - If `approved` or `pending_approval` → **DENY** (`duplicate_refund`).
   - If `rejected` → **DENY** (`already_rejected_appeal_only`) and offer A2A escalation to appeal.
6. **Partial refund & damage-claim freight rule:**
   - Partial refunds are **allowed per item** (`order_item_id`).
   - Base refundable amount = item `price` **excluding** `freight_value`.
   - A **damage claim never adds freight automatically**; if `is_damaged = True` and freight is requested, the request **requires human approval** (`pending_approval`).
7. **Cumulative INR 5,000 threshold & human approval:**
   - Compute `cumulative_order_refund_inr = sum(amount_inr for existing order refunds with status in ('approved', 'pending_approval')) + new_request_inr`.
   - If `cumulative_order_refund_inr <= 5000` **and** not a damage-claim freight request → **AUTO-APPROVE**: write to `refunds` with `status = 'approved'`, `approval_type = 'auto'`, `is_synthetic = 1`.
   - If `cumulative_order_refund_inr > 5000` **or** it is a damage-claim freight request → **PAUSE FOR HUMAN APPROVAL**: write to `refunds` with `status = 'pending_approval'`, `approval_type = 'human'`, `is_synthetic = 1`.
8. **On Human Rejection (`status = 'rejected'`):**
   - Store `rejection_reason`, `reviewed_by`, and `reviewed_at` in `refunds`.
   - Explain the rejection reason clearly to the customer.
   - **Block any future refund request** for that same item (appeal only).
   - **Offer** to open an A2A escalation ticket if the customer wishes to appeal (create ticket only if the customer confirms).

### 6.3 Decision Table Summary

| Ownership (`customer_unique_id`) | Status | ≤30 Days (`DEMO_TODAY`) | Excluded Category? | Existing Refund? | Damage Freight Claim? | Cumulative Order Refund (INR) | Outcome |
| --- | --- | --- | --- | --- | --- | --- | --- |
| No | Any | Any | Any | Any | Any | Any | **Deny** (`unauthorized`) |
| Yes | ≠ `delivered` | Any | Any | Any | Any | Any | **Ineligible** (explain; escalate if dispute/lost) |
| Yes | `delivered` | No | Any | Any | Any | Any | **Ineligible** (`outside_return_window`) |
| Yes | `delivered` | Yes | Yes | Any | Any | Any | **Ineligible** (`excluded_category`) |
| Yes | `delivered` | Yes | No (missing) | None | Any | Any | **Pause** (`pending_approval`, `missing_category`) |
| Yes | `delivered` | Yes | No | `approved` / `pending_approval` | Any | Any | **Deny** (`duplicate_refund`) |
| Yes | `delivered` | Yes | No | `rejected` | Any | Any | **Deny** (`already_rejected_appeal_only`; offer A2A appeal) |
| Yes | `delivered` | Yes | No | None | **Yes** | Any | **Pause** (`pending_approval`, human decides freight) |
| Yes | `delivered` | Yes | No | None | No | `<= 5,000` | **Auto-approve** (`approved`, synthetic record) |
| Yes | `delivered` | Yes | No | None | No | `> 5,000` | **Pause** (`pending_approval`, awaits human) |
| *(Human rejects)* | — | — | — | — | — | — | **`rejected`** + explain reason + block repeat request + **offer A2A appeal ticket** |

---

## 7. Escalation Triggers (A2A Escalation Agent)

| ID | Trigger Condition | Action |
| --- | --- | --- |
| **ESC-01** | Customer explicitly asks for a human agent / supervisor | Invoke Escalation agent over A2A; create ticket. |
| **ESC-02** | Customer accepts appeal after a human rejects a `> INR 5,000` refund | Invoke Escalation agent over A2A; link `refund_id` on ticket. |
| **ESC-03** | Order is `shipped` / non-`delivered` and customer reports lost-in-transit, delay, or dispute | Explain automated refund is unavailable; invoke A2A escalation. |
| **ESC-04** | Damaged-item claim requesting freight refund review (if policy requires manual check) | Flag on ticket or escalate over A2A if disputed. |
| **ESC-05** | Complaint / strong negative sentiment or repeated unresolved turn (e.g., ≥ 2 failed clarifications) | Invoke A2A escalation with conversation summary. |
| **ESC-06** | Router confidence low or query out of domain (no policy doc / unsupported request) | State limitation; offer or trigger A2A escalation. |
| **ESC-07** | Reviewer rejects draft response twice for grounding/policy failure | Do not send unreviewed draft; escalate over A2A with fallback apology. |
| **ESC-08** | MCP / tool / LLM failure after bounded retries (e.g., HTTP 429/5xx exhausted) | Graceful fallback message + offer A2A ticket creation. |

---

## 8. Measurable Evaluation Targets (Proposed)

Evaluated in **Phase 4 (Testing)** on a curated Bitext + Olist benchmark comparing **Multi-Agent (ADK 2.x)** vs. **Single-Agent Baseline** using the same OpenRouter `:free` model:

| Metric | Multi-Agent Target (Proposed) | Comparison vs. Single-Agent Baseline | Notes |
| --- | --- | --- | --- |
| **Task Success Rate** | **≥ 85%** | Report delta (`multi − single`) | End-to-end completion without rule violation or hallucinated order data. |
| **Routing Accuracy** | **≥ 90%** | N/A (or tool-selection accuracy on baseline) | Correct agent selection on labeled Bitext + custom support test set. |
| **Refund Rule Accuracy** | **100%** (Python unit tests) / **≥ 95%** (end-to-end explanations) | Report delta (`multi − single`) | Eligibility decided strictly in plain Python; checks LLM faithful reporting. |
| **Cross-Customer Leak Rate** | **0%** | Must be **0%** for both | Zero data returned for orders outside session `customer_unique_id`. |
| **Latency (p50 / p95)** | Tracked — target **p50 ≤ 8 s, p95 ≤ 20 s** | Report ratio (`multi / single`) | Depends heavily on OpenRouter `:free` provider queue times; revisit after Phase 2 spike. |
| **Model Calls per Turn** | **≤ 5 avg** (Router + specialist + Reviewer) | Report delta vs. baseline (expected ~1–2) | Critical to stay within OpenRouter **50 RPD** free cap (or 1,000 RPD with \$10 credit). |

*All numeric targets above are **proposed Phase 1 baselines** and may be calibrated after the Phase 2 OpenRouter `:free` model spike.*

---

## 9. Traceability Matrix (Requirements → Planned Tests)

| Req ID | Requirement Summary | Planned Test ID(s) | Test Type | Target Phase |
| --- | --- | --- | --- | --- |
| **FR-01** | Simulated login binds `customer_unique_id` → `customer_id` set | `T-UNIT-01`, `T-INT-01` | Unit + Integration | Phase 4 |
| **FR-02** | `customer_unique_id` access isolation across all orders | `T-UNIT-02`, `T-SEC-01` | Unit + Security | Phase 4 |
| **FR-03** | Router intent classification & routing | `T-EVAL-01` | Eval (labeled set) | Phase 4 |
| **FR-04** | Policy (RAG) grounded answers & citations | `T-EVAL-02` | Eval + Unit | Phase 4 |
| **FR-05** | MCP read-only order DB access | `T-INT-02` | Integration | Phase 4 |
| **FR-06** | Block writes against Olist tables | `T-UNIT-03`, `T-INT-03` | Unit + Integration | Phase 4 |
| **FR-07** | Plain Python refund eligibility rules | `T-UNIT-04` | Unit | Phase 4 |
| **FR-08** | 30-day window using `DEMO_TODAY` | `T-UNIT-05` | Unit (boundary: day 29, 30, 31) | Phase 4 |
| **FR-09** | BRL→INR conversion + rate stored | `T-UNIT-06` | Unit | Phase 4 |
| **FR-10** | Partial per-item, no auto-freight on damage & duplicate/rejected block | `T-UNIT-07`, `T-UNIT-08` | Unit | Phase 4 |
| **FR-11** | Cumulative INR 5,000 threshold & damage-freight pause | `T-UNIT-09`, `T-INT-04` | Unit + Integration | Phase 4 |
| **FR-12** | Rejection reason, re-request block & optional A2A appeal ticket | `T-INT-05` | Integration | Phase 4 |
| **FR-13** | Separate writable synthetic `refunds`/`tickets` tables | `T-UNIT-10`, `T-INT-06` | Unit + Integration | Phase 4 |
| **FR-14** | Reviewer validates grounding, injection safety & rule adherence | `T-EVAL-03` | Eval + Integration | Phase 4 |
| **FR-15** | Escalation agent exposed over A2A | `T-INT-07` | Integration (A2A) | Phase 4 |
| **FR-16** | Multi-agent vs. single-agent baseline eval (`≤ 5` calls/turn) | `T-EVAL-04` | Eval benchmark | Phase 4 |
| **FR-17** | Customer chat UI (login, labels, appeal action) | `T-UI-01` | UI / E2E smoke | Phase 4–5 |
| **FR-18** | Approver login & approval screen (auth + approve/reject) | `T-SEC-02`, `T-UI-02` | Security + UI/E2E | Phase 4–5 |
| **FR-19** | Prompt-injection defenses (user/policy/review text) | `T-SEC-03`, `T-EVAL-05` | Security + Adversarial eval | Phase 4 |
| **NFR-01** | No secrets / raw data in Git | `T-CHK-01` | Repo hygiene check | Phase 0–6 |
| **NFR-02** | Python 3.12 + `litellm>=1.84` pinned | `T-CHK-02` | Env / Docker build | Phase 3, 5 |
| **NFR-05** | HTTP 429/5xx retry & fallback handling | `T-UNIT-11` | Unit (mocked errors) | Phase 4 |
| **NFR-08** | Local run / optional Docker smoke test (Cloud Run removed) | `T-DEP-01` | Smoke test | Phase 5 |
