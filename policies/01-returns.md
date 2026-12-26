# Returns Policy

> **Label: SYNTHETIC DEMO POLICY** — Fictional policy created for a non-commercial portfolio project.

## 1. Return Window
You may request a return or refund within **30 calendar days** from the recorded order delivery date (`order_delivered_customer_date`). For demo reproducibility against historical Olist orders (2016–2018), eligibility is checked against the configured reference date (`DEMO_TODAY`), not the current calendar date. Requests submitted after 30 days are automatically ineligible (`outside_return_window`).

## 2. Eligible Order Status
Only orders with status **`delivered`** are eligible for automated return and refund processing. Non-delivered orders (such as `shipped`, `processing`, `invoiced`, `canceled`, or `unavailable`) are ineligible for automated refunds and must follow our cancellations and non-delivered escalation guidance.

## 3. Excluded Categories
Items in the following product categories cannot be returned or refunded:
- `health_beauty` (Health & Beauty)
- `perfumery` (Perfumery)
- `food_drink` (Food & Drink)
- `watches_gifts` (Watches & Gifts)

## 4. Products With No Category
If a product has **no listed category** (blank or missing English translation), it is **not** automatically denied. Provided all other eligibility checks pass, the refund request is routed to **human approval** (`pending_approval`, reason `missing_category`).

## 5. Ownership Verification
Return and refund requests are checked strictly against the logged-in customer's account (`customer_unique_id`). Requests referencing another customer's order are denied (`unauthorized`).
