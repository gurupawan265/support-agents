import { Link } from 'react-router-dom';
import { renderSafeText } from '../utils/safeText.jsx';
import { StatusBadge } from './StatusBadge.jsx';

export function ChatMessage({ message, selected, onSelect }) {
  const isUser = message.role === 'user';
  const citations = Array.isArray(message.citations) ? message.citations : [];
  const hasSources = !isUser && citations.length > 0;

  return (
    <div className={`chat-msg-row ${isUser ? 'user' : 'assistant'}`}>
      <span className="chat-msg-label">{isUser ? 'You' : 'Assistant'}</span>
      <div className={`chat-bubble ${isUser ? 'user' : 'assistant'}${selected ? ' selected' : ''}`}>
        {renderSafeText(message.text)}
      </div>

      {!isUser && message.escalated && message.ticket_id && (
        <div className="chat-meta-card">
          <span>
            Support ticket <code>{message.ticket_id}</code>
          </span>
          <StatusBadge status="warning" label="Escalated · Open" />
        </div>
      )}

      {!isUser && message.preview_id && (
        <div className="chat-meta-card">
          <span>Refund preview ready for your confirmation.</span>
          <Link to="/refund">Review and confirm</Link>
        </div>
      )}

      {hasSources && (
        <button
          type="button"
          className="chat-select-sources"
          onClick={onSelect}
          aria-pressed={selected}
        >
          {selected
            ? `Showing ${citations.length} source${citations.length === 1 ? '' : 's'}`
            : `View ${citations.length} source${citations.length === 1 ? '' : 's'}`}
        </button>
      )}
    </div>
  );
}
