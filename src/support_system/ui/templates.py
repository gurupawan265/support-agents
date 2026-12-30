"""Jinja2 templates with autoescaping, safe markdown subset, and plain-English status labels."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
import re

from jinja2 import DictLoader, Environment, select_autoescape
from markupsafe import Markup, escape

_HUMAN_REASONS: dict[str, str] = {
    "auto_approved": "Eligible for automatic approval (total is within the INR 5,000 limit).",
    "above_threshold": "Order total exceeds INR 5,000, so a human reviewer must approve it.",
    "damage_freight_claim": "Damaged-item claim asking for shipping refund needs human review.",
    "missing_category": "Product has no listed category, so a human reviewer must check it.",
    "excluded_category": "This product category is excluded from returns and refunds.",
    "outside_return_window": "This order is past the 30-day return window.",
    "duplicate_refund": "A refund for this item is already approved or waiting for review.",
    "already_rejected_appeal_only": "A refund for this item was rejected. You can submit an appeal instead.",
    "unauthorized": "This order does not belong to your account.",
    "ineligible_status": "Only delivered orders are eligible for automatic refunds.",
    "missing_delivery_date": "No delivery date is recorded for this order.",
    "invalid_reference_date": "The demo reference date is earlier than the delivery date.",
    "item_not_found": "That item could not be found on this order.",
    "approved": "Approved",
    "approved_without_freight": "Approved (item price only, shipping excluded)",
    "pending_approval": "Waiting for human review",
    "rejected": "Rejected",
    "denied": "Not eligible",
}

_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
_BOLD_RE = re.compile(r"\*\*([^*\n]+)\*\*")
_HEX32_RE = re.compile(r"\b([0-9a-fA-F]{32})\b")
_INR_TEXT_RE = re.compile(r"₹([0-9][0-9,]*(?:\.[0-9]{1,2})?)")


def _indian_group(int_str: str) -> str:
    """Group digits using the Indian numbering system (1234567 -> 12,34,567)."""
    if len(int_str) <= 3:
        return int_str
    last3 = int_str[-3:]
    rest = int_str[:-3]
    groups: list[str] = []
    while len(rest) > 2:
        groups.append(rest[-2:])
        rest = rest[:-2]
    if rest:
        groups.append(rest)
    groups.reverse()
    return ",".join(groups) + "," + last3


def format_inr_indian(val: object) -> str:
    """Format an INR amount with Indian grouping and no trailing `.00`."""
    try:
        raw = str(val).replace(",", "").strip()
        dec = Decimal(raw).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return str(val)
    sign = "-" if dec < 0 else ""
    abs_dec = abs(dec)
    int_part, frac_part = f"{abs_dec:.2f}".split(".")
    grouped = _indian_group(int_part)
    if frac_part == "00":
        return f"{sign}₹{grouped}"
    return f"{sign}₹{grouped}.{frac_part}"


def format_brl_compact(val: object) -> str:
    try:
        dec = Decimal(str(val)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return str(val)
    int_part, frac_part = f"{dec:.2f}".split(".")
    if frac_part == "00":
        return f"R${int_part}"
    return f"R${int_part}.{frac_part}"


def format_short_id(raw_id: object) -> str:
    s = str(raw_id or "").strip()
    if len(s) <= 8:
        return f"#{s.upper()}"
    return f"#{s[:8].upper()}…"


def _fmt_inr_filter(val: object) -> str:
    return format_inr_indian(val)


def _fmt_short_id_filter(val: object) -> str:
    return format_short_id(val)


def _fmt_demo_date_filter(iso_date: str | None) -> str:
    from datetime import date as _date

    if not iso_date:
        return "—"
    try:
        d = _date.fromisoformat(str(iso_date)[:10])
        return d.strftime("%d %b %Y").lstrip("0")
    except ValueError:
        return str(iso_date)


def _fmt_fx_filter(val: object) -> str:
    try:
        num = float(val)  # type: ignore[arg-type]
        return f"{int(num)}" if num.is_integer() else f"{num:g}"
    except (TypeError, ValueError):
        return str(val)


def human_reason(code: str | None) -> str:
    """Convert internal reason/status codes into plain-English sentences."""
    if not code:
        return "—"
    return _HUMAN_REASONS.get(code, code.replace("_", " ").capitalize())


def format_safe_markdown(text: str | None) -> Markup:
    """Safely render `**bold**`, `` `code` ``, short 32-char IDs with hover, and Indian INR format."""
    if not text:
        return Markup("")
    # Escape ALL HTML first so raw tags like <script> remain inert text forever.
    safe = str(escape(text))
    safe = _INR_TEXT_RE.sub(lambda m: format_inr_indian(m.group(1)), safe)
    safe = _HEX32_RE.sub(
        lambda m: f'<span class="short-id" title="{m.group(1)}">#{m.group(1)[:8].upper()}…</span>',
        safe,
    )
    safe = _INLINE_CODE_RE.sub(r"<code>\1</code>", safe)
    safe = _BOLD_RE.sub(r"<strong>\1</strong>", safe)
    return Markup(safe)


_BASE_STYLE = """
<style>
  :root {
    --bg: #f4f6f9;
    --surface: #ffffff;
    --border: #e2e8f0;
    --text: #1e293b;
    --muted: #64748b;
    --primary: #2563eb;
    --primary-dark: #1d4ed8;
    --bubble-user: #2563eb;
    --bubble-bot: #f1f5f9;
    --warn: #d97706;
    --danger: #dc2626;
    --ok-bg: #dcfce7;
    --ok-text: #166534;
    --pend-bg: #fef3c7;
    --pend-text: #92400e;
    --err-bg: #fee2e2;
    --err-text: #991b1b;
  }
  * { box-sizing: border-box; }
  body {
    font-family: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
    max-width: 920px;
    margin: 0 auto;
    padding: 20px 16px 32px;
    color: var(--text);
    background: var(--bg);
    line-height: 1.45;
  }
  header.topbar {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 12px;
    flex-wrap: wrap;
    margin-bottom: 14px;
  }
  .brand { display: flex; align-items: center; gap: 10px; }
  .brand h1 { font-size: 20px; margin: 0; font-weight: 700; }
  .pill {
    display: inline-block;
    font-size: 11px;
    font-weight: 600;
    padding: 3px 8px;
    border-radius: 999px;
    background: #e0f2fe;
    color: #075985;
  }
  .pill-mock { background: #fef3c7; color: #92400e; border: 1px solid #f59e0b; }
  .pill-ok { background: var(--ok-bg); color: var(--ok-text); }
  .pill-pend { background: var(--pend-bg); color: var(--pend-text); }
  .pill-err { background: var(--err-bg); color: var(--err-text); }
  .banner {
    padding: 10px 14px;
    border-radius: 8px;
    margin-bottom: 14px;
    font-size: 13px;
  }
  .banner-mock { background: #fef3c7; border: 1px solid #f59e0b; color: #92400e; font-weight: 600; }
  .banner-info { background: #e0f2fe; border: 1px solid #7dd3fc; color: #075985; }
  .banner-err { background: var(--err-bg); border: 1px solid #f87171; color: var(--err-text); }
  .tabs {
    display: flex;
    gap: 6px;
    border-bottom: 1px solid var(--border);
    margin-bottom: 16px;
  }
  .tab-btn {
    background: transparent;
    color: var(--muted);
    border: none;
    border-bottom: 2px solid transparent;
    border-radius: 0;
    padding: 10px 16px;
    font-size: 14px;
    font-weight: 600;
    cursor: pointer;
  }
  .tab-btn:hover { color: var(--text); background: transparent; }
  .tab-btn.active { color: var(--primary); border-bottom-color: var(--primary); }
  .tab-panel { display: none; }
  .tab-panel.active { display: block; }
  .card {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 18px;
    margin-bottom: 16px;
    box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04);
  }
  .card h2 { font-size: 16px; margin: 0 0 8px; }
  .meta { font-size: 13px; color: var(--muted); margin: 0 0 12px; }
  .chat-window {
    display: flex;
    flex-direction: column;
    gap: 10px;
    min-height: 220px;
    max-height: 460px;
    overflow-y: auto;
    padding: 6px 2px 12px;
  }
  .bubble-row { display: flex; }
  .bubble-row.user { justify-content: flex-end; }
  .bubble-row.bot { justify-content: flex-start; }
  .bubble {
    max-width: 78%;
    padding: 10px 14px;
    border-radius: 14px;
    font-size: 14px;
    white-space: pre-wrap;
    word-break: break-word;
  }
  .bubble-user {
    background: var(--bubble-user);
    color: #ffffff;
    border-bottom-right-radius: 4px;
  }
  .bubble-bot {
    background: var(--bubble-bot);
    color: var(--text);
    border-bottom-left-radius: 4px;
  }
  .bubble code {
    font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
    font-size: 12.5px;
    background: rgba(15, 23, 42, 0.07);
    padding: 1px 5px;
    border-radius: 4px;
  }
  .bubble-user code { background: rgba(255, 255, 255, 0.2); }
  .bubble-label {
    font-size: 11px;
    color: var(--muted);
    margin-bottom: 2px;
  }
  .bubble-wrap { display: flex; flex-direction: column; max-width: 100%; }
  .bubble-row.user .bubble-label { text-align: right; }
  .chat-form {
    display: flex;
    gap: 8px;
    border-top: 1px solid var(--border);
    padding-top: 12px;
    margin-top: 6px;
  }
  .preview-card {
    border: 1px solid #bfdbfe;
    background: #f8fbff;
    border-radius: 10px;
    padding: 14px 16px;
    margin-top: 14px;
    max-width: 480px;
  }
  .preview-card h3 { margin: 0 0 8px; font-size: 14px; }
  .preview-row {
    display: flex;
    justify-content: space-between;
    font-size: 13px;
    padding: 3px 0;
  }
  .preview-row span.lbl { color: var(--muted); }
  .preview-note { font-size: 12.5px; color: #92400e; background: #fef3c7; padding: 6px 10px; border-radius: 6px; margin-top: 8px; }
  .preview-sub { font-size: 11.5px; color: var(--muted); margin-top: 4px; }
  .short-id {
    font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
    font-size: 0.92em;
    border-bottom: 1px dotted #94a3b8;
    cursor: help;
  }
  .picker-step { margin-bottom: 12px; }
  .picker-label { display: block; font-size: 12.5px; font-weight: 600; color: var(--muted); margin-bottom: 5px; }
  .unit-list { display: flex; flex-wrap: wrap; gap: 8px; }
  .unit-chip {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    border: 1px solid #cbd5e1;
    border-radius: 8px;
    padding: 6px 10px;
    font-size: 13px;
    background: #fff;
    cursor: pointer;
  }
  .unit-chip.disabled {
    background: #f1f5f9;
    color: var(--muted);
    cursor: not-allowed;
    border-color: #e2e8f0;
  }
  .unit-badge {
    font-size: 11px;
    font-weight: 600;
    padding: 1px 6px;
    border-radius: 999px;
  }
  .unit-badge-refunded { background: var(--ok-bg); color: var(--ok-text); }
  .unit-badge-pending { background: var(--pend-bg); color: var(--pend-text); }
  .unit-badge-rejected { background: var(--err-bg); color: var(--err-text); }
  table { width: 100%; border-collapse: collapse; font-size: 13.5px; }
  th, td { border-bottom: 1px solid var(--border); padding: 10px 8px; text-align: left; vertical-align: top; }
  th { font-size: 12px; text-transform: uppercase; letter-spacing: 0.03em; color: var(--muted); }
  button {
    background: var(--primary);
    color: #fff;
    border: none;
    border-radius: 8px;
    padding: 8px 14px;
    cursor: pointer;
    font-size: 13.5px;
    font-weight: 600;
  }
  button:hover { background: var(--primary-dark); }
  button:disabled { opacity: 0.6; cursor: wait; }
  button.secondary { background: #e2e8f0; color: #1e293b; }
  button.secondary:hover { background: #cbd5e1; }
  button.warn { background: var(--warn); }
  button.warn:hover { background: #b45309; }
  button.danger { background: var(--danger); }
  button.danger:hover { background: #b91c1c; }
  input[type=text], input[type=password], select {
    padding: 8px 10px;
    border: 1px solid #cbd5e1;
    border-radius: 8px;
    font-size: 13.5px;
    background: #fff;
  }
  select { max-width: 100%; width: 100%; }
  .row { display: flex; gap: 10px; flex-wrap: wrap; align-items: center; }
  footer {
    margin-top: 24px;
    padding-top: 12px;
    border-top: 1px solid var(--border);
    font-size: 12px;
    color: var(--muted);
    display: flex;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 8px;
  }
  footer a { color: var(--muted); }
</style>
"""

_TAB_AND_GUARD_JS = """
<script>
  function showTab(name) {
    document.querySelectorAll('.tab-btn').forEach(function (b) {
      b.classList.toggle('active', b.getAttribute('data-tab') === name);
    });
    document.querySelectorAll('.tab-panel').forEach(function (p) {
      p.classList.toggle('active', p.id === 'tab-' + name);
    });
  }
  function renderProductOptions() {
    var dataEl = document.getElementById('orders-data');
    var orderSel = document.getElementById('order-select');
    var prodSel = document.getElementById('product-select');
    if (!dataEl || !orderSel || !prodSel) return;
    var orders = JSON.parse(dataEl.textContent || '[]');
    var order = orders.find(function (o) { return o.order_id === orderSel.value; });
    prodSel.innerHTML = '';
    if (!order || !order.groups.length) return;
    order.groups.forEach(function (g, idx) {
      var opt = document.createElement('option');
      opt.value = String(idx);
      opt.textContent = g.label;
      prodSel.appendChild(opt);
    });
    renderUnitOptions();
  }
  function renderUnitOptions() {
    var dataEl = document.getElementById('orders-data');
    var orderSel = document.getElementById('order-select');
    var prodSel = document.getElementById('product-select');
    var unitBox = document.getElementById('unit-options');
    var submitBtn = document.getElementById('preview-submit-btn');
    if (!dataEl || !orderSel || !prodSel || !unitBox) return;
    var orders = JSON.parse(dataEl.textContent || '[]');
    var order = orders.find(function (o) { return o.order_id === orderSel.value; });
    unitBox.innerHTML = '';
    if (!order) return;
    var group = order.groups[Number(prodSel.value || 0)];
    if (!group) return;
    var firstEnabled = null;
    group.units.forEach(function (u) {
      var lbl = document.createElement('label');
      lbl.className = 'unit-chip' + (u.disabled ? ' disabled' : '');
      var radio = document.createElement('input');
      radio.type = 'radio';
      radio.name = 'order_item_key';
      radio.value = u.order_item_key;
      radio.required = true;
      if (u.disabled) {
        radio.disabled = true;
      } else if (!firstEnabled) {
        firstEnabled = radio;
      }
      lbl.appendChild(radio);
      var txt = document.createElement('span');
      txt.textContent = 'Unit ' + u.unit_num;
      lbl.appendChild(txt);
      if (u.badge) {
        var b = document.createElement('span');
        b.className = 'unit-badge unit-badge-' + u.badge.toLowerCase();
        b.textContent = u.badge;
        lbl.appendChild(b);
      }
      unitBox.appendChild(lbl);
    });
    if (firstEnabled) {
      firstEnabled.checked = true;
      if (submitBtn) submitBtn.disabled = false;
    } else if (submitBtn) {
      submitBtn.disabled = true;
    }
  }
  document.addEventListener('DOMContentLoaded', function () {
    var win = document.getElementById('chat-window');
    if (win) { win.scrollTop = win.scrollHeight; }
    var form = document.getElementById('chat-form');
    if (form) {
      var submitted = false;
      form.addEventListener('submit', function (e) {
        if (submitted) {
          e.preventDefault();
          return false;
        }
        submitted = true;
        var btn = document.getElementById('send-btn');
        if (btn) {
          btn.disabled = true;
          btn.textContent = 'Sending...';
        }
      });
    }
    var orderSel = document.getElementById('order-select');
    var prodSel = document.getElementById('product-select');
    if (orderSel && prodSel) {
      orderSel.addEventListener('change', renderProductOptions);
      prodSel.addEventListener('change', renderUnitOptions);
      renderProductOptions();
    }
  });
</script>
"""

_TEMPLATES = {
    "customer_login.html": """<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><title>Customer Login — Support Demo</title>""" + _BASE_STYLE + """</head>
<body>
  <header class="topbar">
    <div class="brand">
      <h1>Customer Support</h1>
      <span class="pill">Synthetic Demo</span>
      {% if mock_mode %}<span class="pill pill-mock">MOCK MODEL MODE</span>{% endif %}
    </div>
  </header>
  {% if mock_mode %}<div class="banner banner-mock">MOCK MODEL MODE — No live API calls are made</div>{% endif %}
  <div class="card">
    <h2>Sign in to your account</h2>
    <p class="meta">Simulated login using an Olist <code>customer_unique_id</code>. Your session can only access your own orders.</p>
    {% if error %}<div class="banner banner-err">{{ error }}</div>{% endif %}
    <form method="post" action="/customer/login" class="row">
      <input type="text" name="customer_unique_id" placeholder="customer_unique_id" required style="flex:1; min-width:260px;">
      <button type="submit">Log in</button>
    </form>
    <p class="meta" style="margin-top:14px; margin-bottom:0;">Demo customer ID: <code class="short-id" title="c8460e4251689ba205045f3ea17884a1">#C8460E42…</code> <button type="button" class="secondary" style="padding:2px 8px; font-size:12px;" onclick="navigator.clipboard && navigator.clipboard.writeText('c8460e4251689ba205045f3ea17884a1'); document.querySelector('input[name=customer_unique_id]').value='c8460e4251689ba205045f3ea17884a1';">Use demo ID</button> · <a href="/approver">Approver login</a></p>
  </div>
  <footer>
    <span>Synthetic demo · Demo date {{ demo_today | fmt_demo_date }} · 1 BRL = ₹{{ fx_rate | fmt_fx }}</span>
    <span>Non-commercial portfolio project</span>
  </footer>
</body>
</html>""",
    "customer.html": """<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><title>Customer Support — Demo</title>""" + _BASE_STYLE + _TAB_AND_GUARD_JS + """</head>
<body>
  <header class="topbar">
    <div class="brand">
      <h1>Customer Support</h1>
      <span class="pill">Synthetic Demo</span>
      {% if mock_mode %}<span class="pill pill-mock">MOCK MODEL MODE</span>{% endif %}
    </div>
    <div class="row">
      <span class="meta" style="margin:0;">Account <code class="short-id" title="{{ customer_unique_id }}">{{ customer_unique_id | fmt_short_id }}</code></span>
      <form method="post" action="/customer/logout" style="display:inline;">
        <input type="hidden" name="csrf_token" value="{{ csrf_token }}">
        <button type="submit" class="secondary">Log out</button>
      </form>
    </div>
  </header>

  {% if mock_mode %}<div class="banner banner-mock">MOCK MODEL MODE — No live API calls are made</div>{% endif %}
  {% if banner %}<div class="banner banner-info">{{ banner }}</div>{% endif %}

  <div class="tabs" role="tablist">
    <button type="button" class="tab-btn {{ 'active' if active_tab == 'chat' else '' }}" data-tab="chat" onclick="showTab('chat')">Chat</button>
    <button type="button" class="tab-btn {{ 'active' if active_tab == 'refund' else '' }}" data-tab="refund" onclick="showTab('refund')">Request refund</button>
    <button type="button" class="tab-btn {{ 'active' if active_tab == 'history' else '' }}" data-tab="history" onclick="showTab('history')">My refunds ({{ refunds|length }})</button>
  </div>

  <div id="tab-chat" class="tab-panel {{ 'active' if active_tab == 'chat' else '' }}">
    <div class="card">
      <div id="chat-window" class="chat-window">
        {% for m in chat_history %}
          <div class="bubble-row {{ 'user' if m.role == 'user' else 'bot' }}">
            <div class="bubble-wrap">
              <div class="bubble-label">{{ 'You' if m.role == 'user' else 'Assistant' }}</div>
              <div class="bubble {{ 'bubble-user' if m.role == 'user' else 'bubble-bot' }}">{{ m.text | fmt_md }}</div>
            </div>
          </div>
        {% else %}
          <p class="meta">Ask about return policies, check your order status, or request help from a human agent.</p>
        {% endfor %}
      </div>
      <form id="chat-form" method="post" action="/customer/chat" class="chat-form">
        <input type="hidden" name="csrf_token" value="{{ csrf_token }}">
        <input type="hidden" name="turn_id" value="{{ turn_id }}">
        <input type="text" name="message" placeholder="Type your message..." required style="flex:1; min-width:200px;">
        <button id="send-btn" type="submit">Send</button>
      </form>
    </div>
  </div>

  <div id="tab-refund" class="tab-panel {{ 'active' if active_tab == 'refund' else '' }}">
    <div class="card">
      <h2>Request refund</h2>
      <p class="meta">Choose an order, then a product and unit to check eligibility instantly. Nothing is saved until you click Confirm.</p>
      {% if order_groups %}
        <script type="application/json" id="orders-data">{{ order_groups | tojson }}</script>
        <form method="post" action="/customer/refund/preview">
          <input type="hidden" name="csrf_token" value="{{ csrf_token }}">
          <div class="picker-step">
            <label class="picker-label" for="order-select">1. Order</label>
            <select id="order-select" aria-label="Order">
              {% for o in order_groups %}
                <option value="{{ o.order_id }}">{{ o.label }}</option>
              {% endfor %}
            </select>
          </div>
          <div class="picker-step">
            <label class="picker-label" for="product-select">2. Product</label>
            <select id="product-select" aria-label="Product">
              {% for g in order_groups[0].groups %}
                <option value="{{ loop.index0 }}">{{ g.label }}</option>
              {% endfor %}
            </select>
          </div>
          <div class="picker-step">
            <span class="picker-label">3. Unit</span>
            <div id="unit-options" class="unit-list">
              {% set first_group = order_groups[0].groups[0] %}
              {% for u in first_group.units %}
                <label class="unit-chip {{ 'disabled' if u.disabled else '' }}">
                  <input type="radio" name="order_item_key" value="{{ u.order_item_key }}" required{% if u.disabled %} disabled{% endif %}{% if u.default_checked %} checked{% endif %}>
                  <span>Unit {{ u.unit_num }}</span>
                  {% if u.badge %}<span class="unit-badge unit-badge-{{ u.badge|lower }}">{{ u.badge }}</span>{% endif %}
                </label>
              {% endfor %}
            </div>
          </div>
          <div class="row">
            <label><input type="checkbox" name="is_damaged" value="1"> Item arrived damaged</label>
            <label><input type="checkbox" name="claim_freight" value="1"> Claim shipping refund (damaged items only)</label>
            <button id="preview-submit-btn" type="submit">Preview refund</button>
          </div>
        </form>
      {% else %}
        <p class="meta">No orders found for this account.</p>
      {% endif %}

      {% if preview_card %}
        <div class="preview-card" data-status="{{ preview_card.status }}">
          <h3>{{ preview_card.title }}</h3>
          <div class="preview-row"><span class="lbl">Order</span><span><span class="short-id" title="{{ preview_card.order_id }}">Order {{ preview_card.order_id | fmt_short_id }}</span> · Item {{ preview_card.order_item_id }}</span></div>
          {% if preview_card.show_amounts %}
            <div class="preview-row"><span class="lbl">Item price</span><span>{{ preview_card.price_inr | fmt_inr }}</span></div>
            <div class="preview-row"><span class="lbl">Shipping refund</span><span>{{ preview_card.freight_inr | fmt_inr }}</span></div>
            <div class="preview-row"><span class="lbl">Total</span><strong>{{ preview_card.total_inr | fmt_inr }}</strong></div>
            <div class="preview-sub">Original BRL: {{ preview_card.price_brl_fmt }} item · {{ preview_card.freight_brl_fmt }} shipping</div>
          {% endif %}
          <div class="preview-row"><span class="lbl">Outcome</span><span>{{ preview_card.outcome_label }}</span></div>
          <p class="meta" style="margin:8px 0 0;">{{ preview_card.explanation }}</p>
          {% if preview_card.freight_note %}
            <div class="preview-note">{{ preview_card.freight_note }}</div>
          {% endif %}
          {% if active_preview_id %}
            <form method="post" action="/customer/refund/confirm" style="margin-top:12px;">
              <input type="hidden" name="csrf_token" value="{{ csrf_token }}">
              <input type="hidden" name="preview_id" value="{{ active_preview_id }}">
              <button type="submit" class="warn">Confirm refund</button>
            </form>
          {% endif %}
        </div>
      {% elif last_preview_text %}
        <div class="preview-card">
          <div style="font-size:13.5px; white-space:pre-wrap;">{{ last_preview_text | fmt_md }}</div>
        </div>
      {% endif %}
    </div>
  </div>

  <div id="tab-history" class="tab-panel {{ 'active' if active_tab == 'history' else '' }}">
    <div class="card">
      <h2>My refunds</h2>
      {% if refunds %}
        <table>
          <thead><tr><th>Order</th><th>Status</th><th>Requested</th><th>Approved</th><th>Details</th></tr></thead>
          <tbody>
            {% for r in refunds %}
            <tr data-status="{{ r.status }}">
              <td><span class="short-id" title="{{ r.order_id }}">{{ r.order_id | fmt_short_id }}</span> · Item {{ r.order_item_id }}</td>
              <td>
                {% if r.status in ('approved', 'approved_without_freight') %}
                  <span class="pill pill-ok">{{ r.status | human_reason }}</span>
                {% elif r.status == 'pending_approval' %}
                  <span class="pill pill-pend">{{ r.status | human_reason }}</span>
                {% else %}
                  <span class="pill pill-err">{{ r.status | human_reason }}</span>
                {% endif %}
              </td>
              <td>{{ r.requested_amount_inr | fmt_inr }}</td>
              <td>{% if r.approved_amount_inr is not none %}{{ r.approved_amount_inr | fmt_inr }}{% else %}—{% endif %}</td>
              <td>
                {% if r.rejection_reason %}{{ r.rejection_reason }}{% else %}{{ r.reason_code | human_reason }}{% endif %}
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
  </div>

  <footer>
    <span>Synthetic demo · Demo date {{ demo_today | fmt_demo_date }} · 1 BRL = ₹{{ fx_rate | fmt_fx }}</span>
    <span><a href="/approver">Approver view</a></span>
  </footer>
</body>
</html>""",
    "approver_login.html": """<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><title>Approver Login — Support Demo</title>""" + _BASE_STYLE + """</head>
<body>
  <header class="topbar">
    <div class="brand">
      <h1>Refund Approvals</h1>
      <span class="pill">Synthetic Demo</span>
      {% if mock_mode %}<span class="pill pill-mock">MOCK MODEL MODE</span>{% endif %}
    </div>
  </header>
  {% if mock_mode %}<div class="banner banner-mock">MOCK MODEL MODE — No live API calls are made</div>{% endif %}
  <div class="card">
    <h2>Approver sign in</h2>
    <p class="meta">Separate credentials verified on the server.</p>
    {% if error %}<div class="banner banner-err">{{ error }}</div>{% endif %}
    <form method="post" action="/approver/login" class="row">
      <input type="text" name="username" placeholder="Username" required>
      <input type="password" name="password" placeholder="Password" required>
      <button type="submit">Sign in</button>
    </form>
    <p class="meta" style="margin-top:14px; margin-bottom:0;"><a href="/customer">Back to Customer Chat</a></p>
  </div>
  <footer>
    <span>SYNTHETIC DEMO · Server-side session &amp; CSRF protected</span>
    <span>Non-commercial portfolio project</span>
  </footer>
</body>
</html>""",
    "approver.html": """<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><title>Refund Approvals — Support Demo</title>""" + _BASE_STYLE + """</head>
<body>
  <header class="topbar">
    <div class="brand">
      <h1>Refund Approvals</h1>
      <span class="pill">Synthetic Demo</span>
      {% if mock_mode %}<span class="pill pill-mock">MOCK MODEL MODE</span>{% endif %}
    </div>
    <div class="row">
      <span class="meta" style="margin:0;">Approver <code>{{ username }}</code></span>
      <form method="post" action="/approver/logout" style="display:inline;">
        <input type="hidden" name="csrf_token" value="{{ csrf_token }}">
        <button type="submit" class="secondary">Log out</button>
      </form>
    </div>
  </header>

  {% if mock_mode %}<div class="banner banner-mock">MOCK MODEL MODE — No live API calls are made</div>{% endif %}
  {% if banner %}<div class="banner banner-info">{{ banner }}</div>{% endif %}
  {% if error %}<div class="banner banner-err">{{ error }}</div>{% endif %}

  <div class="card">
    <h2>Pending approvals ({{ pending|length }})</h2>
    {% if pending %}
      <table>
        <thead><tr><th>Order</th><th>Amount</th><th>Why it needs review</th><th>Decision</th></tr></thead>
        <tbody>
          {% for r in pending %}
          <tr data-refund-id="{{ r.refund_id }}">
            <td><strong class="short-id" title="{{ r.order_id }}">{{ r.order_id | fmt_short_id }}</strong> · Item {{ r.order_item_id }}<br><span class="meta">Account <span class="short-id" title="{{ r.customer_unique_id }}">{{ r.customer_unique_id | fmt_short_id }}</span></span></td>
            <td><strong>{{ r.requested_amount_inr | fmt_inr }}</strong></td>
            <td>{{ r.reason_code | human_reason }}{% if r.is_damaged %}<br><span class="meta">Item reported damaged</span>{% endif %}{% if r.claim_freight %}<br><span class="meta">Shipping refund requested</span>{% endif %}</td>
            <td>
              <form method="post" action="/approver/decision" style="margin-bottom:6px;">
                <input type="hidden" name="csrf_token" value="{{ csrf_token }}">
                <input type="hidden" name="refund_id" value="{{ r.refund_id }}">
                <input type="hidden" name="decision" value="approve">
                <button type="submit">Approve</button>
              </form>
              <form method="post" action="/approver/decision" style="margin-bottom:6px;">
                <input type="hidden" name="csrf_token" value="{{ csrf_token }}">
                <input type="hidden" name="refund_id" value="{{ r.refund_id }}">
                <input type="hidden" name="decision" value="approve_without_freight">
                <button type="submit" class="warn">Approve w/o shipping</button>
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

  <footer>
    <span>Synthetic demo · Demo date {{ demo_today | fmt_demo_date }} · 1 BRL = ₹{{ fx_rate | fmt_fx }}</span>
    <span><a href="/customer">Customer chat</a></span>
  </footer>
</body>
</html>""",
}

ENV = Environment(
    loader=DictLoader(_TEMPLATES),
    autoescape=select_autoescape(["html"]),
)
ENV.filters["fmt_md"] = format_safe_markdown
ENV.filters["human_reason"] = human_reason
ENV.filters["fmt_inr"] = _fmt_inr_filter
ENV.filters["fmt_short_id"] = _fmt_short_id_filter
ENV.filters["fmt_demo_date"] = _fmt_demo_date_filter
ENV.filters["fmt_fx"] = _fmt_fx_filter


def render(template_name: str, **context: object) -> str:
    return ENV.get_template(template_name).render(**context)
