import { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { apiRequest } from '../api/client.js';
import { Button } from '../components/Button.jsx';
import { Card } from '../components/Card.jsx';
import { DemoBanner } from '../components/DemoBanner.jsx';

export function LoginPage() {
  const [accountId, setAccountId] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');
  const navigate = useNavigate();

  async function handleSubmit(event) {
    event.preventDefault();
    setError('');
    setSubmitting(true);
    try {
      await apiRequest('/api/customer/login', {
        method: 'POST',
        scope: 'customer',
        skipAuthRedirect: true,
        body: { customer_unique_id: accountId.trim() },
      });
      navigate('/chat', { replace: true });
    } catch (err) {
      setError(err?.message || 'Unable to sign in. Please check your account ID.');
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <main className="main-content" style={{ maxWidth: '480px', paddingTop: '48px' }}>
      <DemoBanner />
      <Card
        title="Customer sign in"
        subtitle="Sign in with a demo account ID. Your session stays in an HttpOnly cookie."
      >
        <form onSubmit={handleSubmit} style={{ display: 'flex', flexDirection: 'column', gap: '16px' }}>
          {error && (
            <div className="status-badge status-danger" role="alert" style={{ borderRadius: '10px', padding: '10px 12px', whiteSpace: 'normal' }}>
              {error}
            </div>
          )}
          <div className="field">
            <label htmlFor="customer-account-id">Account ID</label>
            <input
              id="customer-account-id"
              name="customer_unique_id"
              type="text"
              value={accountId}
              onChange={(event) => setAccountId(event.target.value)}
              placeholder="Enter demo account ID"
              autoComplete="off"
              required
            />
          </div>
          <Button type="submit" block disabled={submitting}>
            {submitting ? 'Signing in...' : 'Sign in'}
          </Button>
          <p style={{ fontSize: '13px', color: 'var(--color-muted)', textAlign: 'center' }}>
            Staff member? <Link to="/approver/login">Go to approver sign in</Link>
          </p>
        </form>
      </Card>
    </main>
  );
}
