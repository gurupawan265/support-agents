import { useEffect, useRef, useState } from 'react';
import { apiRequest } from '../api/client.js';
import { Button } from '../components/Button.jsx';
import { ChatMessage } from '../components/ChatMessage.jsx';
import { ChatSourcesPanel } from '../components/ChatSourcesPanel.jsx';
import { EmptyState } from '../components/EmptyState.jsx';
import { Spinner } from '../components/Spinner.jsx';

const MAX_CHARS = 2000;
const EXAMPLE_QUESTIONS = [
  "Which categories can't be returned?",
  'What is the return window?',
  'Show my recent orders',
];

function findLastCitedIndex(list) {
  for (let i = list.length - 1; i >= 0; i -= 1) {
    if (list[i].role === 'assistant' && Array.isArray(list[i].citations) && list[i].citations.length > 0) {
      return i;
    }
  }
  return null;
}

export function ChatPage({ session }) {
  const [messages, setMessages] = useState(() => Array.isArray(session?.chat_history) ? session.chat_history : []);
  const [turnId, setTurnId] = useState(() => session?.turn_id || '');
  const [draft, setDraft] = useState('');
  const [sending, setSending] = useState(false);
  const [error, setError] = useState('');
  const [selectedIndex, setSelectedIndex] = useState(() =>
    findLastCitedIndex(Array.isArray(session?.chat_history) ? session.chat_history : []),
  );
  const endRef = useRef(null);
  const inputRef = useRef(null);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: 'auto', block: 'end' });
  }, [messages, sending]);

  async function sendMessage() {
    const text = draft.trim();
    if (!text || sending || text.length > MAX_CHARS) return;
    setError('');
    setSending(true);
    const activeTurnId = turnId;
    try {
      const data = await apiRequest('/api/customer/chat', {
        method: 'POST',
        scope: 'customer',
        body: { message: text, turn_id: activeTurnId },
      });
      if (data.next_turn_id) setTurnId(data.next_turn_id);
      if (data.duplicate) {
        setDraft('');
        return;
      }
      const assistantMsg = {
        role: 'assistant',
        text: data.answer || '',
        citations: Array.isArray(data.citations) ? data.citations : [],
        escalated: Boolean(data.escalated),
        ticket_id: data.ticket_id || null,
        preview_id: data.preview_id || null,
      };
      setMessages((prev) => {
        const next = [...prev, { role: 'user', text }, assistantMsg];
        if (assistantMsg.citations.length > 0) {
          setSelectedIndex(next.length - 1);
        }
        return next;
      });
      setDraft('');
    } catch (err) {
      setError(err?.message || 'Unable to send your message right now. Please try again.');
    } finally {
      setSending(false);
    }
  }

  function handleKeyDown(event) {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      sendMessage();
    }
  }

  const selectedCitations =
    selectedIndex !== null && Array.isArray(messages[selectedIndex]?.citations)
      ? messages[selectedIndex].citations
      : [];

  return (
    <>
      <h1>Chat</h1>
      <div className="chat-layout">
        <section className="chat-panel" aria-label="Conversation">
          <div className="chat-messages">
            {messages.length === 0 ? (
              <EmptyState
                title="How can we help today?"
                description="Ask about return policies, check your orders, or ask for help."
                action={
                  <div className="example-chips">
                    {EXAMPLE_QUESTIONS.map((q) => (
                      <button
                        key={q}
                        type="button"
                        className="example-chip"
                        onClick={() => {
                          setDraft(q);
                          inputRef.current?.focus();
                        }}
                      >
                        {q}
                      </button>
                    ))}
                  </div>
                }
              />
            ) : (
              messages.map((msg, idx) => (
                <ChatMessage
                  key={`${msg.role}-${idx}`}
                  message={msg}
                  selected={selectedIndex === idx}
                  onSelect={() => setSelectedIndex(idx)}
                />
              ))
            )}

            {sending && (
              <div className="chat-msg-row assistant">
                <span className="chat-msg-label">Assistant</span>
                <div className="chat-bubble assistant">
                  <Spinner label="Working on it" />
                </div>
              </div>
            )}
            <div ref={endRef} />
          </div>

          <form
            className="chat-composer"
            onSubmit={(event) => {
              event.preventDefault();
              sendMessage();
            }}
          >
            {error && (
              <p className="chat-error-inline" role="alert">
                {error}
              </p>
            )}
            <label htmlFor="chat-composer-input" className="sr-only">
              Message
            </label>
            <textarea
              ref={inputRef}
              id="chat-composer-input"
              className="chat-textarea"
              value={draft}
              onChange={(event) => setDraft(event.target.value.slice(0, MAX_CHARS))}
              onKeyDown={handleKeyDown}
              placeholder="Ask about your order, delivery, or return policy..."
              maxLength={MAX_CHARS}
              disabled={sending}
            />
            <div className="chat-composer-bar">
              <span className="chat-char-count">
                {draft.length} / {MAX_CHARS} · Enter to send, Shift+Enter for new line
              </span>
              <Button type="submit" disabled={sending || !draft.trim()}>
                {sending ? 'Sending...' : 'Send'}
              </Button>
            </div>
          </form>
        </section>

        <ChatSourcesPanel citations={selectedCitations} />
      </div>
    </>
  );
}
