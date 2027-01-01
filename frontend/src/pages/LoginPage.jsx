import { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { apiRequest } from '../api/client.js';
import { Button } from '../components/Button.jsx';
import { Card } from '../components/Card.jsx';
import { DemoBanner } from '../components/DemoBanner.jsx';

const DEMO_CUSTOMER_ID = 'c8460e4251689ba205045f3ea17884a1';

export function LoginPage() {
  const [customerId, setCustomerId] = useState('');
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
        body: { customer_unique_id: customerId.trim() },
      });
      navigate('/chat', { replace: true });
    } catch (err) {
      setError(err?.message || 'Unable to log in. Please check your Customer ID.');
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <main className="main-content" style={{ maxWidth: '460px', paddingTop: '56px' }}>
      <DemoBanner />
      <Card
        title="Customer login"
        subtitle="Sign in with a demo Customer ID. Sessions stay in HttpOnly cookies."
      >
        <form onSubmit={handleSubmit} style={{ display: 'flex', flexDirection: 'column', gap: '16px' }}>
          <div className="field">
            <label htmlFor="customer-id-input">Customer ID</label>
            <input
              id="customer-id-input"
              name="customer_unique_id"
              type="text"
              value={customerId}
              onChange={(event) => setCustomerId(event.target.value)}
              placeholder="Enter Customer ID"
              autoComplete="off"
              aria-invalid={Boolean(error)}
              aria-describedby={error ? 'customer-login-error' : undefined}
              required
            />
            {error && (
              <p
                id="customer-login-error"
                role="alert"
                style={{ fontSize: '13px', color: 'var(--color-danger-text)' }}
              >
                {error}
              </p>
            )}
          </div>

          <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
            <Button type="submit" disabled={submitting} style={{ flex: 1 }}>
              {submitting ? 'Logging in...' : 'Log in'}
            </Button>
            <Button
              type="button"
              variant="secondary"
              onClick={() => {
                setCustomerId(DEMO_CUSTOMER_ID);
                setError('');
              }}
            >
              Use demo ID
            </Button>
          </div>

          <p style={{ fontSize: '13px', color: 'var(--color-muted)', textAlign: 'center' }}>
            Staff reviewer? <Link to="/approver/login">Approver login</Link>
          </p>
        </form>
      </Card>
    </main>
  );
}
