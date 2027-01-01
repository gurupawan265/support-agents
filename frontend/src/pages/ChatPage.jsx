import { useState } from 'react';
import { Button } from '../components/Button.jsx';
import { Card } from '../components/Card.jsx';
import { EmptyState } from '../components/EmptyState.jsx';
import { Modal } from '../components/Modal.jsx';

export function ChatPage() {
  const [modalOpen, setModalOpen] = useState(false);

  return (
    <>
      <h1>Chat</h1>
      <Card subtitle="Shell preview — live chat messages will be wired in the next task.">
        <EmptyState
          title="No messages yet"
          description="Your conversation with the support assistant will appear here."
          action={
            <Button variant="secondary" size="sm" onClick={() => setModalOpen(true)}>
              Open sample modal
            </Button>
          }
        />
      </Card>

      <Modal open={modalOpen} title="Keyboard focus check" onClose={() => setModalOpen(false)}>
        <p style={{ fontSize: '14px', color: 'var(--color-muted)', marginBottom: '16px' }}>
          Press Escape or click outside to close. Focus stays trapped inside this dialog while open.
        </p>
        <Button onClick={() => setModalOpen(false)}>Close</Button>
      </Modal>
    </>
  );
}
