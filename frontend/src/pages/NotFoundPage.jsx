import { Link } from 'react-router-dom';
import { Card } from '../components/Card.jsx';
import { DemoBanner } from '../components/DemoBanner.jsx';

export function NotFoundPage() {
  return (
    <main className="main-content" style={{ maxWidth: '520px', paddingTop: '48px' }}>
      <DemoBanner />
      <Card title="Page not found" subtitle="The page you requested does not exist.">
        <p style={{ display: 'flex', gap: '16px', flexWrap: 'wrap', fontSize: '14px' }}>
          <Link to="/chat">Customer chat</Link>
          <Link to="/login">Customer sign in</Link>
          <Link to="/approver/login">Approver sign in</Link>
        </p>
      </Card>
    </main>
  );
}
