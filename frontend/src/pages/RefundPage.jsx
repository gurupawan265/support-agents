import { useState } from 'react';
import { apiRequest } from '../api/client.js';
import { useLoad } from '../api/useLoad.js';
import { Button } from '../components/Button.jsx';
import { Card } from '../components/Card.jsx';
import { EmptyState } from '../components/EmptyState.jsx';
import { ErrorState } from '../components/ErrorState.jsx';
import { Spinner } from '../components/Spinner.jsx';

export function RefundPage() {
  const { data, error, reload } = useLoad('/api/customer/orders');
  const [choice, setChoice] = useState(null);
  const [damaged, setDamaged] = useState(false);
  const [freight, setFreight] = useState(false);
  const [card, setCard] = useState(null);
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);

  async function run(action) {
    setBusy(true);
    setMessage('');
    try {
      await action();
    } catch (err) {
      setMessage(err.message);
    } finally {
      setBusy(false);
    }
  }

  const preview = () =>
    run(async () => {
      setCard(
        await apiRequest('/api/customer/refund/preview', {
          method: 'POST',
          body: { ...choice, is_damaged: damaged, claim_freight: freight },
        }),
      );
    });

  const confirm = () =>
    run(async () => {
      const res = await apiRequest('/api/customer/refund/confirm', {
        method: 'POST',
        body: { preview_id: card.preview_id },
      });
      setCard(null);
      setChoice(null);
      setMessage(res.message);
      reload();
    });

  if (error) return <ErrorState message={error} onRetry={reload} />;
  if (!data) return <Spinner label="Loading your orders..." />;

  return (
    <>
      <h1>Request refund</h1>
      {data.orders.length === 0 && <EmptyState title="No orders found" />}
      {data.orders.map((order) => (
        <Card key={order.order_id} title={order.label}>
          {order.groups.map((group) => (
            <fieldset key={group.units[0].order_item_key} className="units">
              <legend>{group.label}</legend>
              {group.units.map((unit) => (
                <label key={unit.order_item_key}>
                  <input
                    type="radio"
                    name="unit"
                    disabled={unit.disabled}
                    checked={
                      choice?.order_id === order.order_id &&
                      choice?.order_item_id === unit.order_item_id
                    }
                    onChange={() => {
                      setChoice({ order_id: order.order_id, order_item_id: unit.order_item_id });
                      setCard(null);
                    }}
                  />
                  Unit {unit.unit_num} {unit.badge ? `(${unit.badge})` : ''}
                </label>
              ))}
            </fieldset>
          ))}
        </Card>
      ))}
      <Card>
        <label className="row">
          <input
            type="checkbox"
            checked={damaged}
            onChange={(e) => {
              setDamaged(e.target.checked);
              setCard(null);
            }}
          />
          The item arrived damaged
        </label>
        <label className="row">
          <input
            type="checkbox"
            checked={freight}
            onChange={(e) => {
              setFreight(e.target.checked);
              setCard(null);
            }}
          />
          Also refund shipping (damaged items only)
        </label>
        <Button onClick={preview} disabled={!choice || busy}>Check eligibility</Button>
        {message && <p role="status">{message}</p>}
      </Card>
      {card && (
        <Card title={card.title} subtitle={card.explanation}>
          <p>
            {card.outcome_label}
            {card.show_amounts ? ` · ${card.total_inr_fmt}` : ''}
          </p>
          {card.freight_note && <p>{card.freight_note}</p>}
          {card.preview_id && <Button onClick={confirm} disabled={busy}>Confirm refund</Button>}
        </Card>
      )}
    </>
  );
}
