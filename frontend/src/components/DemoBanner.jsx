import { StatusBadge } from './StatusBadge.jsx';

export function DemoBanner({
  demoDate = '1 Sep 2018',
  fxRate = '16',
  mockMode = false,
}) {
  const formattedRate = String(fxRate).replace(/\.0+$/, '');
  return (
    <div className="demo-banner" role="note" aria-label="Demo notice">
      <div className="demo-banner-main">
        <StatusBadge status="demo" label="Synthetic demo" />
        {mockMode && <StatusBadge status="mock" label="Mock mode" />}
        <span>Demo with synthetic data and no real money.</span>
      </div>
      <span className="demo-banner-meta">
        Demo date {demoDate} · 1 BRL = ₹{formattedRate}
      </span>
    </div>
  );
}
