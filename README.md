# Multi-Agent Customer Support System

> Portfolio project following a structured SDLC — currently in **Phase 0 (Planning)**. No application code has been written yet.

A multi-agent customer support system for a fictional e-commerce store built with **Google ADK 2.x (Python)** and **free OpenRouter models via LiteLLM**. The goal is to demonstrate clean agent orchestration, grounded tool use, safety/escalation guardrails, evaluation, and disciplined engineering practices on a zero-cost (or near-zero-cost) stack.

## Planned Architecture (High-Level)

- **Runtime & Framework:** Python **3.12**, Google ADK 2.x (graph-based workflows)
- **Model Layer:** OpenRouter `:free` models accessed through LiteLLM (`openrouter/<provider>/<model>:free`)
- **Protocols:**
  - **MCP (Model Context Protocol):** Used by the Order agent to query the read-only Olist order database
  - **A2A (Agent2Agent):** Exposes the Escalation agent as a standalone A2A service
- **Planned Agents:**
  1. **Router** agent — classifies intent and routes to the appropriate workflow/agent
  2. **Policy (RAG)** agent — answers questions grounded in **synthetic, labelled** store policy documents
  3. **Order** agent — queries read-only Olist order, item, payment, shipping, and product data via **MCP**
  4. **Refund workflow** agent — orchestrates refund requests using **plain Python eligibility rules** (not LLM decisions); refunds **above INR 5,000** pause for **human approval**; writes **synthetic, labelled** refund records to separate writable tables
  5. **Reviewer** agent — checks draft responses for grounding, policy compliance, tone, and rule adherence before sending
  6. **Escalation** agent — handles complaints, edge cases, and unresolved queries; exposed over **A2A** and writes tickets to separate writable tables
- **Data Architecture (local, git-ignored):**
  - **Read-only tables (Olist):** Brazilian E-Commerce Public Dataset (Kaggle) — never mutated by the app
  - **Writable tables (synthetic):** Separate `refunds` and `tickets` tables containing **synthetic, explicitly labelled** records
  - **Bitext dataset (Hugging Face):** Customer support intents/utterances for routing and evaluation
  - **Currency mapping:** Olist prices are in **BRL**; amounts are converted to **INR** using a configurable fixed conversion rate (`BRL_TO_INR_RATE`, demo-only, non-live FX) to evaluate the **INR 5,000** human-approval threshold deterministically
  - **Demo reference date:** Because Olist orders date from **2016–2018**, return-window checks use a configurable `DEMO_TODAY` date (set in `.env`) rather than the system clock
- **Security (Session Isolation):** A simulated login sets `customer_id` in the session state, and all data-access tools (order MCP, refund, and ticket tools) enforce access strictly to that customer's records only
- **Evaluation:** Compares the multi-agent system against a **single-agent baseline** on **task success**, **routing accuracy**, **latency**, and **model calls per query**

## SDLC Roadmap (6 Weeks, Part-Time)

| Phase | Week | Focus |
| --- | --- | --- |
| Phase 0 — Planning | Week 1 | Feasibility study, repo setup, rules, dataset/license verification |
| Phase 1 — Requirements | Week 1–2 | Functional/non-functional requirements, policy docs (synthetic), Python eligibility rules, eval criteria |
| Phase 2 — Design | Week 2 | ADK 2.x workflow graph, MCP tool contracts, A2A interface, DB schema (read-only Olist vs writable `refunds`/`tickets`), BRL→INR mapping |
| Phase 3 — Build | Week 3–4 | Data loader, MCP order server, Policy RAG, Router/Order/Refund/Reviewer/A2A Escalation agents, LiteLLM/OpenRouter wiring |
| Phase 4 — Testing | Week 5 | Unit tests (Python eligibility rules, MCP tools), integration & A2A tests, evaluation suite, guardrail tuning |
| Phase 5 — Deployment | Week 6 | Docker containerization, Cloud Run deployment (staging/demo) |
| Phase 6 — Maintenance | Week 6 (ongoing) | Runbook, monitoring/quota checks, dependency hygiene, final docs & retrospective |

## Repository Structure (Phase 0)

```text
.
├── docs/
│   └── 01-feasibility.md   # Phase 0 feasibility study & go/no-go decision
├── .env.example            # Environment variable template (no real secrets)
├── .gitignore              # Excludes .env, data/raw/, venvs, caches, logs
├── AGENTS.md               # Project conventions and AI assistant rules
└── README.md               # Project overview
```

## Datasets & Attribution

Raw datasets are **not** committed to this repository (`data/raw/` is git-ignored).

1. **Bitext Customer Support LLM Chatbot Training Dataset** (`bitext/Bitext-customer-support-llm-chatbot-training-dataset`, Hugging Face) — licensed under **CDLA-Sharing-1.0**.
2. **Brazilian E-Commerce Public Dataset by Olist** (Kaggle) — licensed under **CC BY-NC-SA 4.0** (attribution required, non-commercial use only, share-alike for redistributed adaptations).

See [docs/01-feasibility.md](docs/01-feasibility.md) for full license analysis, rate limits, risks, and unverified items.

## Local Setup (Planned for Phase 1–3)

1. Ensure **Python 3.12** is installed (`py -3.12 --version`).
2. Copy `.env.example` to `.env` and fill in your OpenRouter API key and config values.
3. Create a Python 3.12 virtual environment (`py -3.12 -m venv .venv`).
4. Download datasets locally into `data/raw/` following instructions to be added in Phase 3.

## Status

- **Phase 0:** In review (waiting for approval before initial commit and push to `https://github.com/gurupawan265/support-agents`).
