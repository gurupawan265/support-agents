# Damaged Items Policy

> **Label: SYNTHETIC DEMO POLICY** — Fictional policy created for a non-commercial portfolio project.

## 1. Reporting a Damaged Item
If an eligible delivered item arrives damaged, you may request a per-item refund within the **30-day return window** (evaluated against `DEMO_TODAY`), subject to excluded-category and ownership checks.

## 2. Freight Charges on Damage Claims
A damage claim **never adds shipping/freight automatically**. If you request freight reimbursement on a damaged item:
- The requested freight amount is included in the **cumulative INR calculation** for the order.
- The refund request is **always paused for human approval** (`status = pending_approval`, reason `damage_freight_claim`), regardless of whether the amount is below or above INR 5,000.

## 3. Possible Approver Outcomes
A human support approver reviewing a damage-freight request may choose one of three final actions:
1. **`approve`** — Approves the full requested amount, including requested freight.
2. **`approve_without_freight`** — Approves the item price only (`approved_freight_brl = 0`). Both requested and approved amounts are recorded.
3. **`reject`** — Rejects the request with a recorded reason. Rejected items cannot be re-requested and may only be appealed via escalation.
