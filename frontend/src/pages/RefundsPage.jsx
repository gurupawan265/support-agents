import { useState } from 'react';
import { apiRequest } from '../api/client.js';
import { useLoad } from '../api/useLoad.js';
import { Button } from '../components/Button.jsx';
import { Card } from '../components/Card.jsx';
import { EmptyState } from '../components/EmptyState.jsx';
import { ErrorState } from '../components/ErrorState.jsx';
import { Spinner } from '../components/Spinner.jsx';
import { StatusBadge } from '../components/StatusBadge.jsx';
import { renderSafeText } from '../utils/safeText.jsx';

export function RefundsPage() {
  const { data, error, reload } = useLoad('/api/customer/refunds');
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);

  async function appeal(refundId) {
    setBusy(true);
    try {
      const res = await apiRequest('/api/customer/appeal', {
        method: 'POST',
        body: { refund_id: refundId },
      });
      setMessage(res.message);
    } catch (err) {
      setMessage(err.message);
    } finally {
      setBusy(false);
    }
  }

  if (error) return <ErrorState message={error} onRetry={reload} />;
  if (!data) return <Spinner label="Loading your refunds..." />;

  return (
    <>
      <h1>My refunds</h1>
      {message && <p role="status">{renderSafeText(message)}</p>}
      {data.refunds.length === 0 && <EmptyState title="No refund requests yet" />}
      {data.refunds.map((r) => (
        <Card key={r.refund_id} title={`Order ${r.order_short} · item ${r.order_item_id}`}>
          <div className="row">
            <StatusBadge status={r.status} label={r.status_label} />
            <span>{r.approved_amount_inr_fmt || r.requested_amount_inr_fmt}</span>
          </div>
          <p>{r.reason_label}</p>
          {r.can_appeal && (
            <Button variant="secondary" disabled={busy} onClick={() => appeal(r.refund_id)}>
              Appeal this decision
            </Button>
          )}
        </Card>
      ))}
    </>
  );
}
