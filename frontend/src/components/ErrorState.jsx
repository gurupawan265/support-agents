import { AlertCircle } from 'lucide-react';
import { Button } from './Button.jsx';

export function ErrorState({
  title = 'Something went wrong',
  message = 'Unable to load this section. Please try again.',
  onRetry = null,
}) {
  return (
    <div className="state-box" role="alert">
      <AlertCircle size={24} color="var(--color-danger-solid)" aria-hidden="true" />
      <p className="state-title">{title}</p>
      <p className="state-text">{message}</p>
      {typeof onRetry === 'function' && (
        <Button variant="secondary" size="sm" onClick={onRetry}>
          Try again
        </Button>
      )}
    </div>
  );
}
