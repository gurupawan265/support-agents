const VARIANT_MAP = {
  approved: 'success',
  approved_without_freight: 'success',
  refunded: 'success',
  pending: 'warning',
  pending_approval: 'warning',
  mock: 'warning',
  rejected: 'danger',
  denied: 'danger',
  info: 'info',
  demo: 'info',
};

export function StatusBadge({ status = 'neutral', label, className = '' }) {
  const tone = VARIANT_MAP[status] || status || 'neutral';
  const validTones = new Set(['success', 'warning', 'danger', 'info', 'neutral']);
  const finalTone = validTones.has(tone) ? tone : 'neutral';
  const classes = ['status-badge', `status-${finalTone}`, className].filter(Boolean).join(' ');
  return (
    <span className={classes} role="status">
      {label}
    </span>
  );
}
