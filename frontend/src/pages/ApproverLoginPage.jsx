import { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { apiRequest } from '../api/client.js';
import { Button } from '../components/Button.jsx';
import { Card } from '../components/Card.jsx';
import { DemoBanner } from '../components/DemoBanner.jsx';

export function ApproverLoginPage() {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');
  const navigate = useNavigate();

  async function handleSubmit(event) {
    event.preventDefault();
    setError('');
    setSubmitting(true);
    try {
      await apiRequest('/api/approver/login', {
        method: 'POST',
        scope: 'approver',
        skipAuthRedirect: true,
        body: { username: username.trim(), password },
      });
      navigate('/approver', { replace: true });
    } catch (err) {
      setError(err?.message || 'Invalid username or password.');
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <main className="main-content" style={{ maxWidth: '480px', paddingTop: '48px' }}>
      <DemoBanner />
      <Card
        title="Approver sign in"
        subtitle="Separate staff session for reviewing refunds above the automatic threshold."
      >
        <form onSubmit={handleSubmit} style={{ display: 'flex', flexDirection: 'column', gap: '16px' }}>
          {error && (
            <div className="status-badge status-danger" role="alert" style={{ borderRadius: '10px', padding: '10px 12px', whiteSpace: 'normal' }}>
              {error}
            </div>
          )}
          <div className="field">
            <label htmlFor="approver-username">Username</label>
            <input
              id="approver-username"
              name="username"
              type="text"
              value={username}
              onChange={(event) => setUsername(event.target.value)}
              placeholder="Enter username"
              autoComplete="username"
              required
            />
          </div>
          <div className="field">
            <label htmlFor="approver-password">Password</label>
            <input
              id="approver-password"
              name="password"
              type="password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              placeholder="Enter password"
              autoComplete="current-password"
              required
            />
          </div>
          <Button type="submit" block disabled={submitting}>
            {submitting ? 'Signing in...' : 'Sign in'}
          </Button>
          <p style={{ fontSize: '13px', color: 'var(--color-muted)', textAlign: 'center' }}>
            Customer? <Link to="/login">Go to customer sign in</Link>
          </p>
        </form>
      </Card>
    </main>
  );
}
