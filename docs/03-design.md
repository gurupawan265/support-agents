# 03 — System Design (Phase 2)

- **Project:** Multi-Agent Customer Support System (Fictional E-Commerce Store)
- **Branch:** `docs/design` (branched from `docs/requirements`)
- **Inputs:** [docs/01-feasibility.md](01-feasibility.md), [docs/02-requirements.md](02-requirements.md) (Approved)
- **Target Stack:** Python 3.12, Google ADK 2.x, LiteLLM (`>=1.84`), OpenRouter (`:free`), MCP, A2A, SQLite (optional local Docker in Phase 5; Cloud Run removed to stay free)
- **Date:** 2026-12-25
- **Status:** Draft — Pending Phase 2 Review & OpenRouter Spike Results

---

## 1. High-Level Architecture

The system separates **deterministic control flow & business rules (plain Python)** from **language understanding & synthesis (LLM agents)**, **read-only order data (MCP)**, and **human escalation (A2A)**.

```mermaid
flowchart TB
    subgraph UI["Presentation Layer"]
        ChatUI["Customer Chat UI\n(simulated customer_unique_id login)"]
        ApproverUI["Approver Login & Approval Screen\n(separate credentials)"]
    end

    subgraph Core["Main App Service (Cloud Run #1 / Docker)"]
        Session["Session & Auth Context\n[Plain Python]\ncustomer_unique_id -> customer_id[]"]
        WF["ADK 2.x Workflow Graph\n(Router, Policy RAG, Order, Refund, Reviewer)"]
        Rules["Refund Eligibility Engine\n[Plain Python]"]
        RAG["Policy RAG Retriever\n(synthetic policy markdown docs)"]
        RefundDB[("Refunds DB (Main App Owner)\nrefunds.sqlite (synthetic, rw)")]
    end

    subgraph MCP["MCP Order Server (Stdio local / Streamable HTTP cloud)"]
        MCPTools["Read-Only MCP Tools\nauth token + trusted session header\n(no customer_ids in LLM schema)"]
        OlistDB[("Read-Only Olist SQLite\nstore.sqlite (mode=ro)")]
    end

    subgraph A2A["Escalation Service (Cloud Run #2 / A2A)"]
        EscAgent["Escalation Agent\nto_a2a() + Agent Card\n(service-to-service auth)"]
        TicketDB[("Tickets DB (Escalation Owner)\ntickets.sqlite (synthetic, rw)")]
    end

    LLM["OpenRouter :free Models\nvia LiteLLM\n(pinned primary; openrouter/free fallback)"]

    ChatUI --> Session --> WF
    ApproverUI --> RefundDB
    WF --> Rules
    WF --> RAG
    WF -->|"atomic txn\n(after confirm)"| RefundDB
    WF -->|"MCPToolset\n+ S2S Auth"| MCPTools --> OlistDB
    WF -->|"RemoteA2aAgent\n+ S2S Auth"| EscAgent --> TicketDB
    WF -.-> LLM
    EscAgent -.-> LLM
```

---

## 2. ADK 2.x Workflow Graph

Uses ADK 2.x `Workflow(name=..., edges=[...])` with `START`, plain Python callables (auto-wrapped as `FunctionNode`), and `LlmAgent` nodes. Conditional routing uses deterministic `Event(route="...")` outputs — **not** free-form LLM control flow.

```mermaid
flowchart TD
    START(("START")) --> LoadCtx["load_session_context\n[PLAIN CODE]\nbind customer_unique_id -> customer_id[]"]
    LoadCtx --> Sanitize["sanitize_input\n[PLAIN CODE]\nlength limit & injection framing"]
    Sanitize --> Router["router_agent\n[LLM]\nstructured intent + confidence"]
    Router --> Dispatch["dispatch_route\n[PLAIN CODE]\nEvent(route=...) + confidence gate"]

    Dispatch -->|policy| PolicyRAG["policy_retriever\n[PLAIN CODE]\nretrieve synthetic policy chunks"]
    PolicyRAG --> PolicyAgent["policy_agent\n[LLM]\ngrounded policy answer + citations"]

    Dispatch -->|order| OrderAgent["order_agent\n[LLM + MCP]\nread-only order lookups"]

    Dispatch -->|refund| ExtractRefund["refund_param_agent\n[LLM]\nextract order_id, order_item_id, is_damaged, claim_freight"]
    ExtractRefund --> EligRules["evaluate_refund_rules\n[PLAIN CODE]\n30d DEMO_TODAY, status, category, dup/rejected,\ncumulative INR 5000 (incl. req freight), freight gate"]
    EligRules --> SavePreview["save_refund_preview\n[PLAIN CODE]\nstore preview_id + expires_at + consumed=0"]
    SavePreview --> PreviewReply["fixed_refund_preview_template\n[PLAIN CODE — bypasses reviewer]\nshow exact amounts & Confirm button"]

    ConfirmBtn(("Confirm Button\n[preview_id]")) -->|"bypasses router\n& LLM extraction"| PersistRefund["atomic_persist_refund\n[PLAIN CODE: BEGIN IMMEDIATE]\nverify preview unused & unexpired,\nre-check dup/rejected + cumulative (incl. freight),\ndamage-freight/missing-cat -> pending_approval, INSERT"]
    PersistRefund --> RefundReply["fixed_refund_outcome_template\n[PLAIN CODE — bypasses reviewer]\nexplain final outcome"] --> END(("OUTPUT"))

    Dispatch -->|escalate / appeal / low_conf| EscalateA2A["escalation_client\n[A2A: RemoteA2aAgent + S2S Auth]\nwrites to tickets.sqlite"]
    EscalateA2A --> FixedEscTemplate["fixed_escalation_template\n[PLAIN CODE]\nbypasses reviewer"] --> END

    PolicyAgent --> Reviewer["reviewer_agent\n[LLM]\ncheck grounding, injection safety,\nrule agreement"]
    OrderAgent --> Reviewer
    PreviewReply --> END

    Reviewer --> RevGate["review_gate\n[PLAIN CODE]\npass or retry drafting only (max 1)\nNEVER retries refund writes"]
    RevGate -->|retry_draft| DraftNode["drafting_step_only\n[LLM]\nre-draft from locked tool/rule output"]
    DraftNode --> Reviewer
    RevGate -->|fallback_escalate| EscalateA2A
    RevGate -->|pass| END
```

### Plain Code vs. LLM Breakdown
- **Plain Code (`FunctionNode`):** `load_session_context`, `sanitize_input`, `dispatch_route`, `policy_retriever`, `evaluate_refund_rules`, `save_refund_preview`, `atomic_persist_refund`, `fixed_escalation_template`, `review_gate`, `check_customer_ownership`, `brl_to_inr`.
- **LLM (`LlmAgent` via `LiteLlm`):** `router_agent`, `policy_agent`, `order_agent`, `refund_param_agent`, `refund_preview_agent`, `refund_explainer_agent`, `reviewer_agent`, `escalation_agent` (remote A2A).
- **Model-call budget (`≤ 5 avg / turn`, `FR-16`):**
  - Policy / Order turn: `router` (1) + specialist (1–2 with tool call) + `reviewer` (1) = **3–4 calls**.
  - Refund preview turn: `router` (1) + `refund_param` (1) + fixed preview template (**0** explainer/reviewer calls) = **2 calls**.
  - Refund confirm button click: **0** LLM calls (direct atomic write + fixed outcome template).
  - Escalation turn: `router` (1) + A2A escalation (1) + fixed template (**0** reviewer calls) = **2 calls**.
  - **Reviewer retry cap:** max **1** drafting retry (adds at most +2 calls on rare failure: draft + re-review). Reviewer **never** re-runs `atomic_persist_refund` or any write side effect.

---

## 3. Agent Inputs, Outputs & Tools

| Agent | Type | Inputs | Outputs | Tools / Dependencies |
| --- | --- | --- | --- | --- |
| **`router_agent`** | `LlmAgent` | Sanitized user message, brief turn history | Structured JSON: `{intent: policy\|order\|refund\|escalate\|appeal, confidence: float, reason: str}` | None (no side effects) |
| **`policy_agent`** | `LlmAgent` | User message + top-k retrieved synthetic policy chunks (quoted as untrusted data) | Draft answer citing policy section IDs + demo label | None (`policy_retriever` runs before it in plain code) |
| **`order_agent`** | `LlmAgent` | User message (identity injected out-of-band in code, **not** in tool schema) | Draft factual order/item/payment/delivery summary (BRL + INR) | `MCPToolset` (read-only: `list_customer_orders`, `get_order_details`, `get_order_items`, `get_order_payments`) |
| **`refund_param_agent`** | `LlmAgent` | User message + candidate order summary | Structured JSON: `{order_id, order_item_id, is_damaged, claim_freight, reason}` | None (read-only lookup via plain code precedes if needed) |
| **`refund_preview_agent`** | `LlmAgent` | Deterministic `RefundPreview` JSON (no DB write yet) | Draft confirmation prompt showing item, requested BRL/INR, `fx_rate_used`, `DEMO_TODAY`, and whether human approval will apply | None |
| **`refund_explainer_agent`** | `LlmAgent` | Deterministic Python `RefundDecision` JSON (after confirm + atomic write) | Draft customer-facing explanation (exact requested/approved INR/BRL, `fx_rate_used`, `DEMO_TODAY`, appeal option if rejected) | None |
| **`reviewer_agent`** | `LlmAgent` | User message, draft response, authoritative tool/RAG/Python decision JSON | Structured JSON: `{approved: bool, issues: list[str], revised_text: str\|null}` (retries **drafting only**, max 1) | None |
| **`escalation_agent`** | Remote A2A `LlmAgent` | Escalation request payload (`customer_unique_id`, `trigger_code`, `summary`, optional `refund_id`) | Structured response: `{ticket_id, status, message}` | Python tool `create_support_ticket` (writes synthetic row to **`tickets.sqlite`** owned by Escalation service) |

---

## 4. Official API Verification (ADK, MCP, A2A)

Checked against current official docs (`adk.dev`, GitHub `google/adk-python`, `openrouter.ai`):

1. **ADK 2.x Workflow Graph:**
   - `from google.adk import Workflow`
   - `from google.adk.agents import LlmAgent`
   - `from google.adk.workflow import START, JoinNode, Event, node`
   - Plain Python callables auto-wrap as `FunctionNode` (`rerun_on_resume=False`); `LlmAgent` wraps as `_LlmAgentWrapper` (`rerun_on_resume=True`).
   - Conditional routing via `Event(route="...")`.
2. **ADK MCP Integration:**
   - `from google.adk.tools.mcp_tool import MCPToolset`
   - `from google.adk.tools.mcp_tool.mcp_session_manager import StdioConnectionParams, StreamableHTTPConnectionParams`
   - `from mcp import StdioServerParameters`
   - `tool_filter=[...]` restricts exposed tools.
   - Local dev uses `StdioConnectionParams`; Cloud Run uses `StreamableHTTPConnectionParams` (switched via `os.getenv("K_SERVICE")` with bearer auth header).
3. **ADK A2A Integration:**
   - Server: `to_a2a(agent)` (auto-generates `/.well-known/agent-card.json`) served with `uvicorn`.
     *Note: `[Verify exact import path in Phase 3]` against installed `google-adk` 2.x wheel (docs/blogs reference `google.adk.agent_to_a2a` / `google.adk.a2a.utils.agent_to_a2a`).*
   - Client: `from google.adk.agents.remote_a2a_agent import RemoteA2aAgent, AGENT_CARD_WELL_KNOWN_PATH` (with `mode="task"` for discrete task delegation).
   - ADK auto-adapts to `a2a-sdk` `0.3.x` and `1.x.x`.
4. **LiteLLM + OpenRouter:**
   - `from google.adk.models.lite_llm import LiteLlm`
   - **Pinned primary model:** `OPENROUTER_MODEL=openrouter/nvidia/nemotron-3.5-super-vl:free` (verified **5/5** valid tool calls, avg `2.95 s` in Phase 2 spike).
   - **Fallback only:** `OPENROUTER_FALLBACK_MODEL=openrouter/openrouter/free` (meta-router used **only** when the pinned primary model fails or hits `429`/`5xx`).
   - Pin `litellm>=1.84` (avoid compromised `1.82.7` / `1.82.8`).

---

## 5. MCP Tool & A2A Contracts

### 5.1 MCP Order Server Tools (Strictly Read-Only — No Identity Params in LLM Schema)

**Security rule:** `customer_ids` / `customer_unique_id` are **never** exposed in any LLM-visible tool schema. The trusted app injects the signed session identity out-of-band (via server-side request context for `Stdio`, or signed/verified header over `StreamableHTTP`), and the **MCP server itself** verifies ownership before returning rows from `file:data/processed/store.sqlite?mode=ro`.

| Tool Name | LLM-Visible Arguments | Trusted Out-of-Band Context | Returns |
| --- | --- | --- | --- |
| `list_customer_orders` | `limit: int = 10` | `customer_id[]` from verified session | `list[{order_id, order_status, order_purchase_timestamp, order_delivered_customer_date}]` |
| `get_order_details` | `order_id: str` | `customer_id[]` from verified session | `{order_id, order_status, purchase_ts, approved_ts, delivered_ts, estimated_ts}` or `403/not_found` |
| `get_order_items` | `order_id: str` | `customer_id[]` from verified session | `list[{order_item_id, product_id, category_en, price_brl, freight_brl, price_inr, freight_inr}]` |
| `get_order_payments` | `order_id: str` | `customer_id[]` from verified session | `list[{payment_sequential, payment_type, payment_installments, payment_value_brl}]` |

### 5.2 Service-to-Service Auth (A2A & MCP over HTTP)

- **Local (`Stdio` MCP):** Process-isolated child process receives identity only through trusted host wrapper (never LLM args).
- **HTTP (`StreamableHTTP` MCP & A2A on Cloud Run):**
  - Every HTTP request carries `Authorization: Bearer <token>` (Cloud Run IAM ID token in production, or shared `INTERNAL_S2S_TOKEN` from Secret Manager / `.env` in local HTTP dev).
  - Both the MCP HTTP server and A2A Escalation server reject missing/invalid tokens with **`401 Unauthorized`**.
  - MCP HTTP additionally requires an **HMAC-SHA256 signed session identity header with expiry** (`X-Session-Identity`), containing `customer_unique_id`, `iat`, `exp` (e.g., 60 s TTL), and signature computed with `INTERNAL_S2S_SIGNING_SECRET`. The MCP server verifies the signature using constant-time comparison (`hmac.compare_digest`) and rejects expired or tampered headers with `401`.

### 5.2 A2A Contract — Escalation Agent

- **Agent Card endpoint:** `GET /.well-known/agent-card.json`
- **Invocation:** `RemoteA2aAgent(name="escalation_agent", agent_card=f"{ESCALATION_A2A_URL}/{AGENT_CARD_WELL_KNOWN_PATH}", mode="task")`
- **Input payload (JSON in A2A task message):**
  ```json
  {
    "customer_unique_id": "string",
    "trigger_code": "ESC-01 | ESC-02 | ESC-03 | ESC-04 | ESC-05 | ESC-06 | ESC-07 | ESC-08",
    "summary": "string (max 1000 chars)",
    "order_id": "string | null",
    "refund_id": "string | null"
  }
  ```
- **Output payload (JSON):**
  ```json
  {
    "ticket_id": "TKT-...",
    "status": "open",
    "is_synthetic": true,
    "customer_message": "Your request has been escalated..."
  }
  ```

---

## 6. Database Schema & Refund State Transitions

### 6.1 Read-Only Olist Tables (never modified at runtime)
- `customers` (`customer_id` PK, `customer_unique_id` indexed, city, state)
- `orders` (`order_id` PK, `customer_id` FK, `order_status`, timestamps)
- `order_items` (`order_id`, `order_item_id`, `product_id`, `seller_id`, `price`, `freight_value`)
- `order_payments` (`order_id`, `payment_sequential`, `payment_type`, `payment_installments`, `payment_value`)
- `order_reviews` (`review_id`, `order_id`, `review_score`, `review_comment_message`) — *treated as untrusted text*
- `products` (`product_id` PK, `product_category_name`)
- `product_category_name_translation` (`product_category_name`, `product_category_name_english`)
- `sellers` (`seller_id` PK, city, state)

### 6.2 Writable Synthetic Databases (Separate Service Ownership)

- **Read-only Olist DB:** `data/processed/store.sqlite` (opened `mode=ro` by MCP server only — `FR-06`).
- **Refunds DB (owned exclusively by Main App):** `data/processed/refunds.sqlite`
- **Tickets DB (owned exclusively by Escalation A2A Service):** `data/processed/tickets.sqlite`

```sql
-- data/processed/refunds.sqlite (Main App owner)
CREATE TABLE refunds (
    refund_id TEXT PRIMARY KEY,
    order_id TEXT NOT NULL,
    order_item_id INTEGER NOT NULL,
    customer_unique_id TEXT NOT NULL,
    requested_amount_brl REAL NOT NULL,
    requested_freight_brl REAL NOT NULL DEFAULT 0.0,
    requested_amount_inr REAL NOT NULL,
    approved_amount_brl REAL,
    approved_freight_brl REAL,
    approved_amount_inr REAL,
    fx_rate_used REAL NOT NULL,
    demo_today_used TEXT NOT NULL,
    is_damaged INTEGER NOT NULL DEFAULT 0,
    claim_freight INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL CHECK (status IN ('approved', 'approved_without_freight', 'pending_approval', 'rejected')),
    approval_type TEXT NOT NULL CHECK (approval_type IN ('auto', 'human')),
    reason_code TEXT,
    rejection_reason TEXT,
    reviewed_by TEXT,
    reviewed_at TEXT,
    is_synthetic INTEGER NOT NULL DEFAULT 1 CHECK (is_synthetic = 1),
    source TEXT NOT NULL DEFAULT 'synthetic',
    created_at TEXT NOT NULL
);

CREATE INDEX idx_refunds_order ON refunds (order_id);
CREATE INDEX idx_refunds_item ON refunds (order_id, order_item_id);

-- Server-side one-time refund previews (Main App owner)
CREATE TABLE refund_previews (
    preview_id TEXT PRIMARY KEY,
    customer_unique_id TEXT NOT NULL,
    order_id TEXT NOT NULL,
    order_item_id INTEGER NOT NULL,
    requested_amount_brl REAL NOT NULL,
    requested_freight_brl REAL NOT NULL DEFAULT 0.0,
    requested_amount_inr REAL NOT NULL, -- includes requested_freight_brl when claim_freight=1
    fx_rate_used REAL NOT NULL,
    demo_today_used TEXT NOT NULL,
    is_damaged INTEGER NOT NULL DEFAULT 0,
    claim_freight INTEGER NOT NULL DEFAULT 0,
    expires_at TEXT NOT NULL,
    consumed INTEGER NOT NULL DEFAULT 0 CHECK (consumed IN (0, 1)),
    created_at TEXT NOT NULL
);
```

```sql
-- data/processed/tickets.sqlite (Escalation A2A Service owner)
CREATE TABLE tickets (
    ticket_id TEXT PRIMARY KEY,
    customer_unique_id TEXT NOT NULL,
    order_id TEXT,
    refund_id TEXT,
    trigger_code TEXT NOT NULL,
    summary TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed')),
    is_synthetic INTEGER NOT NULL DEFAULT 1 CHECK (is_synthetic = 1),
    source TEXT NOT NULL DEFAULT 'synthetic',
    created_at TEXT NOT NULL
);
```

#### Atomic Refund Write Transaction (`BEGIN IMMEDIATE`)
Clicking the **Confirm** button sends `preview_id` **directly** to `atomic_persist_refund` — skipping the router and LLM extraction. The preview works **only once**. Inside one atomic SQLite transaction:
1. `BEGIN IMMEDIATE;`
2. Load preview by `preview_id`; verify `customer_unique_id` matches session, `consumed = 0`, and `expires_at > now` → abort & `ROLLBACK` otherwise.
3. Mark `UPDATE refund_previews SET consumed = 1 WHERE preview_id = ? AND consumed = 0;` (confirm `rowcount == 1`).
4. Check existing rows in `refunds` for `(order_id, order_item_id)` with status in `('approved', 'approved_without_freight', 'pending_approval', 'rejected')` → abort & `ROLLBACK` if found.
5. Compute `requested_amount_inr = round((requested_amount_brl + (requested_freight_brl if claim_freight else 0.0)) * fx_rate_used, 2)`.
6. Compute `cumulative_order_refund_inr = COALESCE(SUM(COALESCE(approved_amount_inr, requested_amount_inr)), 0) + requested_amount_inr` for `order_id` where `status IN ('approved', 'approved_without_freight', 'pending_approval')` (includes **requested freight** in the INR total).
7. Route outcome:
   - If product has **no category** → **`status = 'pending_approval'`**, `approval_type = 'human'`, `reason_code = 'missing_category'`, `approved_* = NULL`.
   - Else if `is_damaged = 1` and `claim_freight = 1` → **`status = 'pending_approval'`**, `approval_type = 'human'`, `reason_code = 'damage_freight_claim'`, `approved_* = NULL`.
   - Else if `cumulative_order_refund_inr > 5000` → **`status = 'pending_approval'`**, `approval_type = 'human'`, `reason_code = 'above_threshold'`, `approved_* = NULL`.
   - Otherwise → **`status = 'approved'`**, `approval_type = 'auto'`, `reason_code = 'auto_approved'`, `approved_* = requested_*`.
8. `INSERT INTO refunds ...;`
9. `COMMIT;`

#### Approver Action Guard
Every approver action (`approve`, `approve_without_freight`, `reject`) executes conditionally:
```sql
UPDATE refunds
SET status = ?, approved_amount_brl = ?, approved_freight_brl = ?,
    approved_amount_inr = ?, rejection_reason = ?, reviewed_by = ?, reviewed_at = ?
WHERE refund_id = ? AND status = 'pending_approval';
```
If `rowcount == 0`, return **`409 Conflict`** — already finalized rows can never be overwritten.

### 6.3 Refund State Machine

```mermaid
stateDiagram-v2
    [*] --> Previewing: Refund request submitted
    Previewing --> Denied: unauthorized / ineligible / duplicate / already_rejected_appeal_only
    Previewing --> AwaitingConfirm: rules pass (no write yet)
    AwaitingConfirm --> Cancelled: Customer declines
    AwaitingConfirm --> AtomicWrite: Customer explicitly confirms
    AtomicWrite --> Approved: BEGIN IMMEDIATE passes AND no damage-freight claim AND cumulative_inr <= 5000
    AtomicWrite --> PendingApproval: BEGIN IMMEDIATE passes AND (damage-freight claim OR cumulative_inr > 5000)
    PendingApproval --> Approved: Approver approves full requested amount
    PendingApproval --> ApprovedWithoutFreight: Approver approves item price only (approved_freight_brl = 0)
    PendingApproval --> Rejected: Approver rejects (logs rejection_reason)
    Rejected --> EscalatedAppeal: Customer opts in to appeal (A2A ticket)
    Approved --> [*]
    ApprovedWithoutFreight --> [*]
    Denied --> [*]
    Cancelled --> [*]
    EscalatedAppeal --> [*]
```

*Invariant:* Any item with a row in `approved`, `approved_without_freight`, `pending_approval`, or `rejected` cannot receive a new refund request (`FR-10`, `FR-12`).

---

## 7. Session, Auth, Prompt-Injection & Error Handling Design

- **Customer session (`FR-01`, `FR-02`, `FR-17`):** Simulated login accepts `customer_unique_id`, validates against read-only `customers`, resolves `customer_id[]` once into server-side session state. Every MCP/refund/ticket call injects `customer_unique_id` / `customer_id[]` out-of-band in code — **never** in LLM-visible tool schemas.
- **Approver auth (`FR-18`):** Separate login screen checked against env-configured credentials (`APPROVER_USERNAME`, `APPROVER_PASSWORD_HASH` — never hardcoded). Unauthenticated access to approve / approve-without-freight / reject endpoints returns `401`. Approver session stores `reviewed_by`.
- **Service-to-service auth:** A2A and HTTP MCP endpoints require `Authorization: Bearer <token>` (Cloud Run IAM ID token or `INTERNAL_S2S_TOKEN`), rejecting unauthenticated calls with `401`. HTTP MCP also verifies an **HMAC-SHA256 signed `X-Session-Identity` header with expiry** (`iat`/`exp`, verified with `hmac.compare_digest`).
- **Prompt-injection defenses (`FR-19`):**
  1. Delimit all untrusted inputs (user message, retrieved policy chunks, Olist review comments) inside structured tags (`<untrusted_input>...</untrusted_input>`).
  2. Never pass raw instructions from user/review/policy text into SQL, tool auth fields, or Python rule overrides.
  3. Plain Python enforces ownership, eligibility, cumulative INR 5,000 threshold, and duplicate/rejected blocks unconditionally.
  4. `reviewer_agent` checks for instruction-following leakage or contradictions with Python decision JSON before output.
- **Error handling (`NFR-05`, `NFR-06`):**
  - Wrap `LiteLlm` calls with bounded retries (max 2, exponential backoff) on HTTP `429` / `5xx`.
  - Fall back to `OPENROUTER_FALLBACK_MODEL` (`openrouter/openrouter/free`) **only** when the pinned primary model fails or is rate-limited.
  - If retries exhaust, return a polite fallback message and offer A2A ticket creation (`ESC-08`).
  - Log structured events (no secrets or full PII) with latency, model name, route, and call count.

---

## 8. Folder Structure

```text
.
├── docs/
│   ├── 01-feasibility.md
│   ├── 02-requirements.md
│   └── 03-design.md
├── spikes/
│   └── test_openrouter_tools.py   # throwaway Phase 2 spike
├── data/
│   ├── raw/                       # git-ignored (Bitext, Olist CSVs)
│   └── processed/                 # git-ignored (store.sqlite ro, refunds.sqlite rw, tickets.sqlite rw)
├── policies/                      # synthetic, labelled store policy markdown docs
├── src/
│   └── support_system/
│       ├── config.py              # env config (DEMO_TODAY, BRL_TO_INR_RATE, thresholds)
│       ├── auth.py                # customer_unique_id lookup & approver auth
│       ├── db/
│       │   ├── loader.py          # Olist CSV -> read-only store.sqlite
│       │   └── refunds_db.py      # Main App owner: refunds & refund_previews (refunds.sqlite)
│       ├── rules/
│       │   └── refund_rules.py    # pure Python eligibility + FX + cumulative check
│       ├── rag/
│       │   └── policy_retriever.py
│       ├── mcp_server/
│       │   └── order_server.py    # read-only MCP order tools
│       ├── a2a_escalation/
│       │   ├── server.py          # standalone A2A Escalation service
│       │   └── tickets_db.py      # A2A service owner: tickets (tickets.sqlite)
│       ├── agents/
│       │   ├── workflow.py        # ADK 2.x Workflow graph
│       │   ├── router.py
│       │   ├── policy.py
│       │   ├── order.py
│       │   ├── refund.py
│       │   ├── reviewer.py
│       │   └── baseline_single.py # single-agent baseline for Phase 4 eval
│       └── ui/
│           ├── customer_app.py    # Customer chat UI
│           └── approver_app.py    # Approver login & approval screen
├── tests/
│   ├── unit/
│   ├── integration/
│   ├── security/
│   └── eval/
├── Dockerfile
├── pyproject.toml
├── .env.example
├── .gitignore
├── AGENTS.md
└── README.md
```

---

## 9. Ordered Build Tasks (Mapped to Requirement IDs)

| # | Build Task (Phase 3) | Requirement IDs |
| --- | --- | --- |
| 1 | Project scaffold (`pyproject.toml`, Python 3.12, `litellm>=1.84`, `config.py`) | `NFR-01`, `NFR-02`, `NFR-09` |
| 2 | Olist read-only SQLite loader + verify excluded category spellings | `FR-05`, `FR-06`, `NFR-10` |
| 3 | Separate writable DBs: `refunds.sqlite` (Main App) and `tickets.sqlite` (Escalation A2A) | `FR-13`, `FR-15` |
| 4 | Session & auth module (`customer_unique_id` → `customer_id[]`, approver auth, S2S tokens) | `FR-01`, `FR-02`, `FR-18` |
| 5 | Plain Python refund rules (`DEMO_TODAY`, BRL→INR, cumulative INR 5,000, damage freight, `approve_without_freight`, atomic `BEGIN IMMEDIATE`, duplicate/rejected block) + unit tests | `FR-07`–`FR-12`, `NFR-04` |
| 6 | Read-only MCP order server (`Stdio` + `StreamableHTTP` with S2S auth & out-of-band identity verification) | `FR-02`, `FR-05`, `FR-06` |
| 7 | Synthetic labelled policy markdown docs + local RAG retriever | `FR-04`, `NFR-10` |
| 8 | Standalone A2A Escalation agent service + `create_support_ticket` | `FR-15` |
| 9 | LiteLLM wrapper with retry/fallback & structured logging | `NFR-05`–`NFR-07` |
| 10 | ADK 2.x Workflow graph + Router, Policy, Order, Refund, Reviewer agents + prompt-injection framing | `FR-03`, `FR-14`, `FR-19` |
| 11 | Customer chat UI & Approver login/approval screen | `FR-17`, `FR-18` |
| 12 | Single-agent baseline + evaluation harness | `FR-16` |
| 13 | Optional local Dockerfile (`python:3.12-slim`) with pre-downloaded `fastembed` (`BAAI/bge-small-en-v1.5`) embedding model baked into the image (no runtime download at startup). *Scope change (2026-12-26):* Cloud Run deployment removed so the project stays free. | `NFR-08` |

---

## 10. Architecture Decision Records (ADRs)

| ID | Decision | Alternative Considered | Why Alternative Was Rejected |
| --- | --- | --- | --- |
| **ADR-01** | **ADK 2.x `Workflow` graph** mixing `FunctionNode` + `LlmAgent` | Pure LLM-driven multi-agent chat (`sub_agents` handoff only) | Less deterministic, higher risk of loops/missed rules, and harder to enforce the `≤ 5` calls/turn cap on OpenRouter `:free`. |
| **ADR-02** | **Plain Python refund rules** | LLM prompt-based eligibility checks | LLMs can miscalculate dates, cumulative sums, or FX rates and can be prompt-injected. Business rules must be 100% deterministic. |
| **ADR-03** | **Three separate SQLite files**: `store.sqlite` (`mode=ro`, Olist), `refunds.sqlite` (Main App owner), `tickets.sqlite` (Escalation A2A owner) | Single shared writable SQLite file | Engine-level read-only mode prevents accidental Olist mutations, and per-service DB ownership prevents cross-service write coupling. |
| **ADR-04** | **`customer_unique_id` in session**, mapped to `customer_id[]` | Using per-order `customer_id` as login ID | In Olist, each order generates a new `customer_id`, so returning customers cannot see all of their orders using a single `customer_id`. |
| **ADR-05** | **MCP for order DB** (`Stdio` local, `StreamableHTTP` Cloud Run) | Direct in-process SQL functions | MCP demonstrates protocol-standard tool isolation, `tool_filter` scoping, and clean local-vs-cloud transport separation. |
| **ADR-06** | **A2A for Escalation agent** (`to_a2a` + `RemoteA2aAgent`) | Local Python sub-agent | A2A fulfills the portfolio requirement for interoperable, independently deployable agent services. |
| **ADR-07** | **LiteLLM + OpenRouter `:free`** with fallback model | Vendor-locked Gemini API only | Project constraint requires zero-cost OpenRouter `:free` models and easy model swapping via `.env`. |
| **ADR-08** | **Configurable static `BRL_TO_INR_RATE` & `DEMO_TODAY`** | Live FX API and system clock | System clock makes all 2016–2018 Olist orders expired; live FX breaks test reproducibility and adds external API failure points. |
| **ADR-09** | **Pinned primary `:free` model**; `openrouter/openrouter/free` as fallback only | Using `openrouter/free` meta-router as primary | Meta-router can switch underlying models silently between requests, harming reproducibility and evaluation comparisons. |
| **ADR-10** | **Atomic `BEGIN IMMEDIATE` refund writes** after explicit customer confirmation | Non-transactional check-then-insert or auto-writing without confirmation | Prevents race conditions past the duplicate/INR 5,000 checks and prevents accidental writes from ambiguous LLM extraction. |
| **ADR-11** | **Fixed deterministic templates for refund preview & outcome** (no explainer or reviewer LLM call) | LLM `refund_preview_agent` / `refund_explainer_agent` + `reviewer_agent` | Eliminates hallucinated BRL/INR amounts/FX/dates, avoids unnecessary latency & OpenRouter `:free` quota burn (preview 4→2 calls, confirm 2→0 calls), and guarantees exact agreement with plain-Python rule decisions. |
| **ADR-12** | **Single FastAPI server + Jinja2 (`autoescape=True`) for `/customer` and `/approver`**, direct picker→preview (0 LLM calls), and `UI_MOCK_MODE=1` | Two separate UI processes or a JS/Streamlit frontend | Keeps separate HttpOnly session cookies, CSRF tokens, and PBKDF2 approver auth with zero extra frontend dependencies, built-in XSS escaping, simpler Cloud Run deployment, and offline zero-quota UI testing. |
| **ADR-13** | **Add `/api` JSON router sharing `UISessionStore`, HttpOnly cookies, CSRF checks, and `ui/service.py` with the Jinja routes to power a future Vite + React (`.jsx`) frontend** | Rewriting the backend as a separate API service or duplicating logic in a SPA using JWTs in `localStorage` | Keeping the JSON API inside `create_ui_app` preserves server-side HttpOnly sessions, `X-CSRF-Token` validation, zero client-side business rules, and backwards compatibility with the existing Jinja UI while allowing a cleaner, responsive React frontend with exact pinned versions and no `dangerouslySetInnerHTML`. |
| **ADR-14** | **Hand-written Python orchestrator** (`SupportWorkflow`) instead of the ADK `Workflow` graph in ADR-01 and Section 2 | ADK 2.x `Workflow` graph | Documents what was built: branching is explicit Python and unit-testable. ADK still provides the agents, runner, MCP and A2A. |
| **ADR-15** | **Staff ticket API on the escalation service** (`GET /tickets`, `POST /tickets/{id}/close`, bearer auth) | UI reading `tickets.sqlite` directly | Keeps the database ownership set by ADR-03. |

---

## 11. OpenRouter `:free` Tool-Calling Spike Results

- **Script:** [spikes/test_openrouter_tools.py](../spikes/test_openrouter_tools.py) (5 runs per model, 1.5 s delay between calls, OpenRouter OpenAI-compatible HTTP endpoint via stdlib while `litellm` is not yet installed in Python 3.12).
- **Date run:** 2026-12-25 · **Total API requests used across spike:** **15** (5 × `nvidia/nemotron-3.5-super-vl:free` + 5 × `openrouter/free` + 5 × initial rejected candidate; failed HTTP 429 requests count toward daily OpenRouter quota).
- **Pass criteria:** Exact tool name `get_order_status` with valid JSON arguments `{"order_id": "abc123456789"}`.
- **Live Free-Model Catalog Check (`GET https://openrouter.ai/api/v1/models`, 2026-12-25):**
  - Total free models with `tools: true`: **15**
  - `nvidia/nemotron-3.5-super-vl:free` → **LIVE FREE** (`prompt: "0"`, `completion: "0"`, `tools: true`) — **PINNED PRIMARY**.
  - `openrouter/free` → **LIVE FREE** (`prompt: "0"`, `completion: "0"`, `tools: true`) — **FALLBACK ONLY**.

### Summary Table (Real Results)

| Model | Role | Pass Rate | Avg Latency | Successful Call Range | Notes |
| --- | --- | --- | --- | --- | --- |
| **`nvidia/nemotron-3.5-super-vl:free`** | **Pinned primary** | **5/5 (100%)** | **`2.95 s`** | `1.87 s – 4.40 s` | Zero errors, zero 429s |
| **`openrouter/free`** | **Fallback only** | **5/5 (100%)** | `3.91 s` | `1.79 s – 6.61 s` | Served by `nvidia/nemotron-3.5-super-vl:free` (×3), `liquid/lfm-3-1.7b:free` (×1), `nvidia/nemotron-3.5-lightning:free` (×1) |
| Initial candidate (upstream 429) | Rejected | **1/5 (20%)** | `1.39 s` (pass: `3.22 s`) | `3.22 s` | 4/5 failed with upstream **HTTP 429** (`Google AI Studio`) |

### Per-Run Results (`nvidia/nemotron-3.5-super-vl:free` — 5 API Requests)

| Run | Result | Latency | Served Model | Error |
| --- | --- | --- | --- | --- |
| 1 | **PASS** | `3.29 s` | `nvidia/nemotron-3.5-super-vl:free` | — |
| 2 | **PASS** | `2.18 s` | `nvidia/nemotron-3.5-super-vl:free` | — |
| 3 | **PASS** | `3.00 s` | `nvidia/nemotron-3.5-super-vl:free` | — |
| 4 | **PASS** | `1.87 s` | `nvidia/nemotron-3.5-super-vl:free` | — |
| 5 | **PASS** | `4.40 s` | `nvidia/nemotron-3.5-super-vl:free` | — |

### Per-Run Results (`openrouter/free` Fallback — 5 API Requests)

| Run | Result | Latency | Served Model | Error |
| --- | --- | --- | --- | --- |
| 1 | **PASS** | `1.88 s` | `nvidia/nemotron-3.5-super-vl:free` | — |
| 2 | **PASS** | `1.79 s` | `liquid/lfm-3-1.7b:free` | — |
| 3 | **PASS** | `6.61 s` | `nvidia/nemotron-3.5-lightning:free` | — |
| 4 | **PASS** | `4.44 s` | `nvidia/nemotron-3.5-super-vl:free` | — |
| 5 | **PASS** | `4.81 s` | `nvidia/nemotron-3.5-super-vl:free` | — |

### Known Issue — Free-Tier Latency (Target Unchanged: `p50 ≤ 8 s, p95 ≤ 20 s`)
Real per-call timings observed in Phase 3 Task 6a on `openrouter/nvidia/nemotron-3.5-super-vl:free` (`2026-12-26`):
- **Order query (`4` calls, `28.15 s` total, passed first try):**
  - `router_agent`: **`10.070 s`** (1 call)
  - `order_agent` (stdio MCP spawn + tool call + answer): **`9.624 s`** (2 calls)
  - `reviewer_agent`: **`8.454 s`** (1 call)
- **Policy query (`2` calls, `15.76 s` total, abstained on missing chunk before `top_k=5`):**
  - `router_agent`: **`2.363 s`** (1 call)
  - `policy_agent`: **`11.952 s`** (1 call; `~1.4 s` local embedding lookup)
- *Note:* The original Requirements target (**`p50 ≤ 8 s, p95 ≤ 20 s`**) is intentionally **kept unchanged** as the benchmark goal. Actual latency currently exceeds it due to OpenRouter `:free` queue variance and sequential multi-agent hops; we will measure and optimize (e.g., faster `:free` model comparison, persistent MCP session, caching) in Phase 4 Testing.

### Decision
- **Pinned primary:** `openrouter/nvidia/nemotron-3.5-super-vl:free` (in `.env.example` and `§4`).
- **Fallback only:** `openrouter/openrouter/free` (used strictly on primary failure / HTTP `429` / `5xx`).
- *Limitation:* Spike used OpenRouter's HTTP API directly via Python stdlib (since `litellm` isn't installed in Python 3.12 yet); re-verify through `LiteLlm` in Phase 3 Build task #9.
