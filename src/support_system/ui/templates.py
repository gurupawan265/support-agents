"""Jinja2 templates with autoescaping enabled against XSS in chat/review text."""

from __future__ import annotations

from jinja2 import DictLoader, Environment, select_autoescape

_BASE_STYLE = """
<style>
  body { font-family: system-ui, -apple-system, sans-serif; max-width: 960px; margin: 24px auto; padding: 0 16px; color: #1f2937; background: #f8fafc; }
  .banner { padding: 10px 14px; border-radius: 8px; margin-bottom: 14px; font-size: 14px; }
  .banner-mock { background: #fef3c7; border: 1px solid #f59e0b; color: #92400e; font-weight: 600; }
  .banner-info { background: #e0f2fe; border: 1px solid #38bdf8; color: #075985; }
  .banner-err { background: #fee2e2; border: 1px solid #ef4444; color: #991b1b; }
  .card { background: #fff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 16px; margin-bottom: 16px; }
  h1, h2 { margin-top: 0; }
  .meta { font-size: 13px; color: #475569; margin-bottom: 12px; }
  .msg { padding: 8px 12px; border-radius: 8px; margin: 8px 0; white-space: pre-wrap; }
  .msg-user { background: #dbeafe; }
  .msg-bot { background: #f1f5f9; }
  table { width: 100%; border-collapse: collapse; font-size: 14px; }
  th, td { border: 1px solid #cbd5e1; padding: 8px; text-align: left; vertical-align: top; }
  th { background: #f1f5f9; }
  button { background: #2563eb; color: #fff; border: none; border-radius: 6px; padding: 7px 12px; cursor: pointer; font-size: 13px; }
  button.secondary { background: #475569; }
  button.warn { background: #d97706; }
  button.danger { background: #dc2626; }
  input[type=text], input[type=password], select { padding: 6px 8px; border: 1px solid #cbd5e1; border-radius: 6px; }
  .row { display: flex; gap: 10px; flex-wrap: wrap; align-items: center; }
</style>
"""

_TEMPLATES = {
    "customer_login.html": """<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><title>Customer Login — Support Demo</title>""" + _BASE_STYLE + """</head>
<body>
  {% if mock_mode %}<div class="banner banner-mock">MOCK MODEL MODE — No live OpenRouter API calls are made</div>{% endif %}
  <div class="banner banner-info">SYNTHETIC DEMO · <strong>DEMO_TODAY={{ demo_today }}</strong> · Static rate: <code>BRL_TO_INR_RATE={{ fx_rate }}</code></div>
  <div class="card">
    <h1>Customer Support Login</h1>
    <p class="meta">Simulated login using an Olist <code>customer_unique_id</code>. Sessions are isolated to your orders only.</p>
    {% if error %}<div class="banner banner-err">{{ error }}</div>{% endif %}
    <form method="post" action="/customer/login" class="row">
      <input type="text" name="customer_unique_id" placeholder="customer_unique_id" required style="width: 320px;">
      <button type="submit">Log in</button>
    </form>
    <p class="meta" style="margin-top:12px;">Example demo multi-order ID: <code>c8460e4251689ba205045f3ea17884a1</code> · Approver? <a href="/approver">Go to Approver Login</a></p>
  </div>
</body>
</html>""",
    "customer.html": """<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><title>Customer Support Chat — Demo</title>""" + _BASE_STYLE + """</head>
<body>
  {% if mock_mode %}<div class="banner banner-mock">MOCK MODEL MODE — No live OpenRouter API calls are made</div>{% endif %}
  <div class="banner banner-info">
    SYNTHETIC DEMO · <strong>DEMO_TODAY={{ demo_today }}</strong> · Rate: <code>BRL_TO_INR_RATE={{ fx_rate }}</code> ·
    Logged in as <code>{{ customer_unique_id }}</code>
    <form method="post" action="/customer/logout" style="display:inline; float:right;">
      <input type="hidden" name="csrf_token" value="{{ csrf_token }}">
      <button type="submit" class="secondary">Log out</button>
    </form>
  </div>

  {% if banner %}<div class="banner banner-info">{{ banner }}</div>{% endif %}

  <div class="card">
    <h2>Support Chat</h2>
    {% for m in chat_history %}
      <div class="msg {{ 'msg-user' if m.role == 'user' else 'msg-bot' }}"><strong>{{ 'You' if m.role == 'user' else 'Assistant' }}:</strong> {{ m.text }}</div>
    {% else %}
      <p class="meta">Ask a policy question, check an order, or request escalation.</p>
    {% endfor %}
    <form method="post" action="/customer/chat" class="row" style="margin-top:10px;">
      <input type="hidden" name="csrf_token" value="{{ csrf_token }}">
      <input type="text" name="message" placeholder="Type your message..." required style="flex:1; min-width:260px;">
      <button type="submit">Send</button>
    </form>
  </div>

  <div class="card">
    <h2>Request Refund (Order &amp; Item Picker — 0 LLM calls)</h2>
    <p class="meta">Goes directly to deterministic Python rules and creates a one-time preview.</p>
    {% if order_items %}
      <form method="post" action="/customer/refund/preview">
        <input type="hidden" name="csrf_token" value="{{ csrf_token }}">
        <div class="row">
          <select name="order_item_key" required>
            {% for item in order_items %}
              <option value="{{ item.order_id }}|{{ item.order_item_id }}">
                Order {{ item.order_id }} · Item {{ item.order_item_id }} · {{ item.order_status }} · Delivered {{ item.delivered_date or 'N/A' }} · BRL {{ item.price }} (+{{ item.freight_value }} freight) · {{ item.category_en or 'no category' }}
              </option>
            {% endfor %}
          </select>
        </div>
        <div class="row" style="margin-top:8px;">
          <label><input type="checkbox" name="is_damaged" value="1"> Item arrived damaged</label>
          <label><input type="checkbox" name="claim_freight" value="1"> Claim freight reimbursement (requires human approval)</label>
          <button type="submit">Preview Refund</button>
        </div>
      </form>
    {% else %}
      <p class="meta">No orders found for this account.</p>
    {% endif %}

    {% if last_preview_text %}
      <div class="msg msg-bot" style="margin-top:12px;">{{ last_preview_text }}</div>
    {% endif %}
    {% if active_preview_id %}
      <form method="post" action="/customer/refund/confirm" style="margin-top:8px;">
        <input type="hidden" name="csrf_token" value="{{ csrf_token }}">
        <input type="hidden" name="preview_id" value="{{ active_preview_id }}">
        <button type="submit" class="warn">Confirm Refund ({{ active_preview_id }})</button>
      </form>
    {% endif %}
  </div>

  <div class="card">
    <h2>Your Refund Records (Synthetic)</h2>
    {% if refunds %}
      <table>
        <thead><tr><th>Refund ID</th><th>Order / Item</th><th>Status</th><th>Requested (INR)</th><th>Approved (INR)</th><th>Reason / Action</th></tr></thead>
        <tbody>
          {% for r in refunds %}
          <tr>
            <td><code>{{ r.refund_id }}</code></td>
            <td><code>{{ r.order_id }}</code> / {{ r.order_item_id }}</td>
            <td><strong>{{ r.status }}</strong></td>
            <td>{{ r.requested_amount_inr }}</td>
            <td>{{ r.approved_amount_inr if r.approved_amount_inr is not none else '—' }}</td>
            <td>
              {% if r.rejection_reason %}{{ r.rejection_reason }}{% else %}{{ r.reason_code or '—' }}{% endif %}
              {% if r.status == 'rejected' %}
                <form method="post" action="/customer/appeal" style="margin-top:6px;">
                  <input type="hidden" name="csrf_token" value="{{ csrf_token }}">
                  <input type="hidden" name="refund_id" value="{{ r.refund_id }}">
                  <button type="submit" class="danger">Appeal Rejected Refund</button>
                </form>
              {% endif %}
            </td>
          </tr>
          {% endfor %}
        </tbody>
      </table>
    {% else %}
      <p class="meta">No synthetic refund records yet for this account.</p>
    {% endif %}
  </div>
</body>
</html>""",
    "approver_login.html": """<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><title>Approver Login — Support Demo</title>""" + _BASE_STYLE + """</head>
<body>
  {% if mock_mode %}<div class="banner banner-mock">MOCK MODEL MODE — No live OpenRouter API calls are made</div>{% endif %}
  <div class="card">
    <h1>Human Approver Login</h1>
    <p class="meta">Separate credentials enforced on the server (<code>APPROVER_USERNAME</code> / <code>APPROVER_PASSWORD_HASH</code>).</p>
    {% if error %}<div class="banner banner-err">{{ error }}</div>{% endif %}
    <form method="post" action="/approver/login" class="row">
      <input type="text" name="username" placeholder="Username" required>
      <input type="password" name="password" placeholder="Password" required>
      <button type="submit">Sign in</button>
    </form>
    <p class="meta" style="margin-top:12px;">Customer? <a href="/customer">Go to Customer Chat</a></p>
  </div>
</body>
</html>""",
    "approver.html": """<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><title>Refund Approvals — Support Demo</title>""" + _BASE_STYLE + """</head>
<body>
  {% if mock_mode %}<div class="banner banner-mock">MOCK MODEL MODE — No live OpenRouter API calls are made</div>{% endif %}
  <div class="banner banner-info">
    SYNTHETIC DEMO · Signed in as Approver <code>{{ username }}</code>
    <form method="post" action="/approver/logout" style="display:inline; float:right;">
      <input type="hidden" name="csrf_token" value="{{ csrf_token }}">
      <button type="submit" class="secondary">Log out</button>
    </form>
  </div>
  {% if banner %}<div class="banner banner-info">{{ banner }}</div>{% endif %}
  {% if error %}<div class="banner banner-err">{{ error }}</div>{% endif %}

  <div class="card">
    <h2>Pending Refund Approvals</h2>
    {% if pending %}
      <table>
        <thead><tr><th>Refund ID</th><th>Customer / Order / Item</th><th>Requested (BRL / INR)</th><th>Reason</th><th>Actions</th></tr></thead>
        <tbody>
          {% for r in pending %}
          <tr>
            <td><code>{{ r.refund_id }}</code></td>
            <td><code>{{ r.customer_unique_id }}</code><br><code>{{ r.order_id }}</code> / item {{ r.order_item_id }}</td>
            <td>Item: BRL {{ r.requested_amount_brl }}<br>Freight: BRL {{ r.requested_freight_brl }}<br><strong>Total: INR {{ r.requested_amount_inr }}</strong></td>
            <td><code>{{ r.reason_code }}</code>{% if r.is_damaged %}<br>Damaged claim{% endif %}{% if r.claim_freight %}<br>Freight claimed{% endif %}</td>
            <td>
              <form method="post" action="/approver/decision" style="margin-bottom:4px;">
                <input type="hidden" name="csrf_token" value="{{ csrf_token }}">
                <input type="hidden" name="refund_id" value="{{ r.refund_id }}">
                <input type="hidden" name="decision" value="approve">
                <button type="submit">Approve</button>
              </form>
              <form method="post" action="/approver/decision" style="margin-bottom:4px;">
                <input type="hidden" name="csrf_token" value="{{ csrf_token }}">
                <input type="hidden" name="refund_id" value="{{ r.refund_id }}">
                <input type="hidden" name="decision" value="approve_without_freight">
                <button type="submit" class="warn">Approve w/o Freight</button>
              </form>
              <form method="post" action="/approver/decision" class="row">
                <input type="hidden" name="csrf_token" value="{{ csrf_token }}">
                <input type="hidden" name="refund_id" value="{{ r.refund_id }}">
                <input type="hidden" name="decision" value="reject">
                <input type="text" name="rejection_reason" placeholder="Reason required" required style="width:140px;">
                <button type="submit" class="danger">Reject</button>
              </form>
            </td>
          </tr>
          {% endfor %}
        </tbody>
      </table>
    {% else %}
      <p class="meta">No refunds currently waiting for human approval.</p>
    {% endif %}
  </div>
</body>
</html>""",
}

ENV = Environment(
    loader=DictLoader(_TEMPLATES),
    autoescape=select_autoescape(["html"]),
)


def render(template_name: str, **context: object) -> str:
    return ENV.get_template(template_name).render(**context)
