import { Loader2 } from 'lucide-react';

export function Spinner({ label = 'Loading...' }) {
  return (
    <div className="spinner-wrap" role="status" aria-live="polite">
      <Loader2 size={18} className="spinner-icon" aria-hidden="true" />
      <span>{label}</span>
    </div>
  );
}
