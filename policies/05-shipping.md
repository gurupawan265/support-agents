# Shipping and Order Tracking Policy

> **Label: SYNTHETIC DEMO POLICY** — Fictional policy created for a non-commercial portfolio project. No carrier SLAs or free-shipping thresholds are defined in approved requirements.

## 1. Checking Order Status and Delivery Dates
Logged-in customers can ask the support assistant to view their own orders' status and recorded timestamps (purchase, approval, carrier handover, customer delivery, and estimated delivery date) retrieved from the read-only order database.

## 2. Delays and Lost-in-Transit Orders
If an order is still in `shipped` or another non-`delivered` status and you report a delay, missing delivery, or lost package, automated refunds are not available. The system will offer to escalate your issue via a synthetic **support ticket** (A2A Escalation service) so a human can investigate.

## 3. Cross-Customer Privacy
Order tracking strictly enforces session ownership. You can only view orders linked to your own `customer_unique_id`.
