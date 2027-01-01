import { Inbox } from 'lucide-react';

export function EmptyState({ title = 'Nothing here yet', description = '', action = null }) {
  return (
    <div className="state-box">
      <Inbox size={24} color="var(--color-muted)" aria-hidden="true" />
      <p className="state-title">{title}</p>
      {description && <p className="state-text">{description}</p>}
      {action}
    </div>
  );
}
