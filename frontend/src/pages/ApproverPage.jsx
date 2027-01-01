import { useState } from 'react';
import { apiRequest } from '../api/client.js';
import { useLoad } from '../api/useLoad.js';
import { Button } from '../components/Button.jsx';
import { Card } from '../components/Card.jsx';
import { EmptyState } from '../components/EmptyState.jsx';
import { ErrorState } from '../components/ErrorState.jsx';
import { Spinner } from '../components/Spinner.jsx';

export function ApproverPage() {
  const { data, error, reload } = useLoad('/api/approver/pending');
  const [reasons, setReasons] = useState({});
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);

  async function decide(refundId, decision) {
    setBusy(true);
    setMessage('');
    try {
      const res = await apiRequest('/api/approver/decision', {
        method: 'POST',
        body: { refund_id: refundId, decision, rejection_reason: reasons[refundId] || '' },
      });
      setMessage(`Saved: ${res.status_label}`);
    } catch (err) {
      setMessage(err.message);
    } finally {
      setBusy(false);
      reload();
    }
  }

  if (error) return <ErrorState message={error} onRetry={reload} />;
  if (!data) return <Spinner label="Loading pending refunds..." />;

  return (
    <>
      <h1>Pending refunds</h1>
      {message && <p role="status">{message}</p>}
      {data.pending.length === 0 && <EmptyState title="Nothing waiting for review" />}
      {data.pending.map((r) => (
        <Card
          key={r.refund_id}
          title={`Order ${r.order_short} · item ${r.order_item_id} · ${r.requested_amount_inr_fmt}`}
          subtitle={`Customer ${r.customer_short} · ${r.reason_label}`}
        >
          <div className="row">
            <Button disabled={busy} onClick={() => decide(r.refund_id, 'approve')}>Approve</Button>
            {r.is_damaged && r.claim_freight && (
              <Button
                variant="secondary"
                disabled={busy}
                onClick={() => decide(r.refund_id, 'approve_without_freight')}
              >
                Approve without shipping
              </Button>
            )}
          </div>
          <div className="row">
            <input
              className="grow"
              aria-label="Rejection reason"
              placeholder="Rejection reason (required to reject)"
              maxLength={500}
              value={reasons[r.refund_id] || ''}
              onChange={(e) => setReasons({ ...reasons, [r.refund_id]: e.target.value })}
            />
            <Button
              variant="danger"
              disabled={busy || !reasons[r.refund_id]?.trim()}
              onClick={() => decide(r.refund_id, 'reject')}
            >
              Reject
            </Button>
          </div>
        </Card>
      ))}
    </>
  );
}
