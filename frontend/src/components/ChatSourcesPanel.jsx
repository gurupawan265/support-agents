import { useState } from 'react';
import { FileText } from 'lucide-react';
import { apiRequest } from '../api/client.js';
import { Card } from './Card.jsx';
import { EmptyState } from './EmptyState.jsx';
import { ErrorState } from './ErrorState.jsx';
import { Modal } from './Modal.jsx';
import { Spinner } from './Spinner.jsx';

export function ChatSourcesPanel({ citations }) {
  const [modalOpen, setModalOpen] = useState(false);
  const [activeCitation, setActiveCitation] = useState('');
  const [section, setSection] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  async function loadCitation(citation) {
    setActiveCitation(citation);
    setModalOpen(true);
    setLoading(true);
    setError('');
    setSection(null);
    try {
      const data = await apiRequest(
        `/api/policies/section?citation=${encodeURIComponent(citation)}`,
        { scope: 'customer' },
      );
      setSection(data);
    } catch (err) {
      setError(err?.message || 'Unable to load this policy section.');
    } finally {
      setLoading(false);
    }
  }

  return (
    <aside aria-label="Answer sources">
      <Card title="Sources" subtitle="Policy sections used for the selected answer.">
        {citations.length === 0 ? (
          <EmptyState
            title="No sources"
            description="Select an answer with policy citations to inspect its exact text."
          />
        ) : (
          <div className="sources-panel">
            {citations.map((citation) => (
              <button
                key={citation}
                type="button"
                className="source-item-btn"
                onClick={() => loadCitation(citation)}
              >
                <FileText size={16} aria-hidden="true" style={{ flexShrink: 0, marginTop: '2px' }} />
                <span>{citation}</span>
              </button>
            ))}
          </div>
        )}
      </Card>

      <Modal
        open={modalOpen}
        title={section?.citation || activeCitation || 'Policy section'}
        onClose={() => setModalOpen(false)}
      >
        {loading && <Spinner label="Loading policy section..." />}
        {!loading && error && (
          <ErrorState
            title="Could not load section"
            message={error}
            onRetry={() => loadCitation(activeCitation)}
          />
        )}
        {!loading && !error && section && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
            <p style={{ fontSize: '12.5px', color: 'var(--color-muted)' }}>
              {section.doc_title} · Synthetic demo policy
            </p>
            <div className="policy-modal-body">{section.text}</div>
          </div>
        )}
      </Modal>
    </aside>
  );
}
