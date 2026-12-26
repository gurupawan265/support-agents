# Refunds Policy

> **Label: SYNTHETIC DEMO POLICY** — Fictional policy created for a non-commercial portfolio project. All refund records created by this system are synthetic (`is_synthetic = 1`).

## 1. Partial Refunds and Shipping Fees
Partial refunds are **allowed per individual order item** (`order_item_id`). By default, refundable amounts cover the **item price only** and **exclude shipping/freight charges**. For damaged-item freight claims, see the Damaged Items Policy.

## 2. Currency Conversion
Original order prices are recorded in Brazilian Reais (**BRL**). For refund threshold evaluation, amounts are converted to Indian Rupees (**INR**) using the configured static demo conversion rate (`BRL_TO_INR_RATE`, not a live FX rate). Every refund record stores the requested BRL amount, INR amount, and the `fx_rate_used`.

## 3. Auto-Approval and Cumulative INR 5,000 Threshold
The **INR 5,000** approval threshold applies to the **cumulative total** of all `approved`, `approved_without_freight`, and `pending_approval` refunds on the order **including the new request**:
- **Cumulative total ≤ INR 5,000** (and no missing category or damage-freight claim): **auto-approved** (`status = approved`).
- **Cumulative total > INR 5,000**: paused for **human approval** (`status = pending_approval`).

## 4. Preview and Confirmation
Before any refund record is written, the system shows a one-time, time-limited **refund preview** listing the item, BRL/INR amounts, conversion rate, reference date (`DEMO_TODAY`), and whether human approval will be required. Nothing is saved until you click **Confirm**. Each preview works **only once** and expires after its TTL.

## 5. Duplicate and Rejected Requests
- Only one active or approved refund is allowed per order item (`duplicate_refund`).
- Once a refund request for an item has been **rejected** by a human approver, you **cannot request a refund for that same item again** (`already_rejected_appeal_only`). Your only option is to submit an appeal via escalation.
