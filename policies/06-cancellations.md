# Cancellations and Non-Delivered Orders Policy

> **Label: SYNTHETIC DEMO POLICY** — Fictional policy created for a non-commercial portfolio project. No pre-shipment cancellation time window is defined in approved requirements.

## 1. Non-Delivered Order Statuses
Automated refunds apply **only** to orders with status **`delivered`**. Orders in any other status — including `shipped`, `processing`, `invoiced`, `canceled`, or `unavailable` — are **ineligible** for automated refund processing (`ineligible_status`).

## 2. Disputed or Stuck Orders
If your non-`delivered` order is delayed, disputed, or you need help resolving a cancellation issue, the support assistant will escalate your request to the **Escalation service (A2A)** and create a synthetic support ticket (`tickets.sqlite`) with a ticket ID and summary of your issue.

## 3. Escalation for Human Help
You may also request a human agent at any time. All escalation responses use a fixed confirmation template with your synthetic ticket ID and status.
