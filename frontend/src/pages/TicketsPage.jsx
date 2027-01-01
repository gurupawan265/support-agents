import { useState } from 'react';
import { apiRequest } from '../api/client.js';
import { useLoad } from '../api/useLoad.js';
import { Button } from '../components/Button.jsx';
import { Card } from '../components/Card.jsx';
import { EmptyState } from '../components/EmptyState.jsx';
import { ErrorState } from '../components/ErrorState.jsx';
import { Spinner } from '../components/Spinner.jsx';

export function TicketsPage() {
  const [status, setStatus] = useState('open');
  const { data, error, reload } = useLoad(`/api/approver/tickets?status=${status}`);
  const [notes, setNotes] = useState({});
  const [message, setMessage] = useState('');

  async function close(ticketId) {
    setMessage('');
    try {
      await apiRequest(`/api/approver/tickets/${encodeURIComponent(ticketId)}/close`, {
        method: 'POST',
        body: { resolution_note: notes[ticketId] },
      });
      setMessage(`Closed ${ticketId}`);
    } catch (err) {
      setMessage(err.message);
    }
    reload();
  }

  return (
    <>
      <h1>Support tickets</h1>
      <div className="row">
        {['open', 'closed'].map((s) => (
          <Button
            key={s}
            size="sm"
            variant={status === s ? 'primary' : 'secondary'}
            onClick={() => setStatus(s)}
          >
            {s === 'open' ? 'Open' : 'Closed'}
          </Button>
        ))}
      </div>
      {message && <p role="status">{message}</p>}
      {error && <ErrorState message={error} onRetry={reload} />}
      {!error && !data && <Spinner label="Loading tickets..." />}
      {data?.tickets.length === 0 && <EmptyState title={`No ${status} tickets`} />}
      {data?.tickets.map((t) => (
        <Card key={t.ticket_id} title={`${t.ticket_id} · ${t.trigger_label || 'Escalated request'}`} subtitle={t.summary}>
          {t.transcript && (
            <details>
              <summary>Conversation</summary>
              <pre className="transcript">{t.transcript}</pre>
            </details>
          )}
          {status === 'open' ? (
            <div className="row">
              <input
                className="grow"
                aria-label="Resolution note"
                placeholder="What did you do?"
                maxLength={500}
                value={notes[t.ticket_id] || ''}
                onChange={(e) => setNotes({ ...notes, [t.ticket_id]: e.target.value })}
              />
              <Button disabled={!notes[t.ticket_id]?.trim()} onClick={() => close(t.ticket_id)}>
                Close ticket
              </Button>
            </div>
          ) : (
            <p>
              Closed by {t.closed_by}: {t.resolution_note}
            </p>
          )}
        </Card>
      ))}
    </>
  );
}
