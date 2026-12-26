# Human Review and Appeals Policy

> **Label: SYNTHETIC DEMO POLICY** — Fictional policy created for a non-commercial portfolio project.

## 1. When Human Approval Is Required
An otherwise eligible refund request is paused with status **`pending_approval`** and sent to a human support approver if **any** of the following apply:
1. The order's cumulative refund total (including the new request and any requested freight) **exceeds INR 5,000**.
2. The request is a **damaged-item claim requesting freight reimbursement** (`damage_freight_claim`).
3. The product has **no listed category** (`missing_category`).

## 2. Final Decisions
Human approvers review paused requests through an authenticated approval screen. Once a request is finalized (`approved`, `approved_without_freight`, or `rejected`), the decision cannot be overwritten by a second approver action.

## 3. Rejections and Appeals
If a human approver **rejects** your refund request:
- The rejection reason is recorded and explained clearly to you.
- The item is permanently blocked from new refund requests (`already_rejected_appeal_only`).
- You are **offered** the option to open an **escalation ticket** (handled by the Escalation service over A2A) to appeal the decision. A ticket is created **only** if you choose to appeal.
