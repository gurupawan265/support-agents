import { useEffect, useState } from 'react';
import { Navigate, useNavigate } from 'react-router-dom';
import { apiRequest, registerUnauthorizedHandler } from '../api/client.js';
import { ErrorState } from '../components/ErrorState.jsx';
import { Spinner } from '../components/Spinner.jsx';

export function ProtectedRoute({ scope, endpoint, loginPath, render }) {
  const navigate = useNavigate();
  const [attempt, setAttempt] = useState(0);
  const [status, setStatus] = useState('loading');
  const [session, setSession] = useState(null);
  const [errorMessage, setErrorMessage] = useState('');

  useEffect(() => {
    registerUnauthorizedHandler(scope, () => {
      navigate(loginPath, { replace: true });
    });
    return () => registerUnauthorizedHandler(scope, null);
  }, [scope, loginPath, navigate]);

  useEffect(() => {
    let cancelled = false;

    async function verify() {
      try {
        const data = await apiRequest(endpoint, { scope, skipAuthRedirect: true });
        if (cancelled) return;
        setSession(data);
        setStatus('authenticated');
      } catch (err) {
        if (cancelled) return;
        if (err && err.status === 401) {
          setStatus('unauthenticated');
          return;
        }
        setErrorMessage(err?.message || 'Unable to verify your session.');
        setStatus('error');
      }
    }

    verify();
    return () => {
      cancelled = true;
    };
  }, [endpoint, scope, attempt]);

  function handleRetry() {
    setStatus('loading');
    setErrorMessage('');
    setAttempt((n) => n + 1);
  }

  if (status === 'loading') {
    return (
      <main className="main-content">
        <Spinner label="Checking session..." />
      </main>
    );
  }

  if (status === 'unauthenticated') {
    return <Navigate to={loginPath} replace />;
  }

  if (status === 'error') {
    return (
      <main className="main-content">
        <ErrorState
          title="Session check failed"
          message={errorMessage}
          onRetry={handleRetry}
        />
      </main>
    );
  }

  return render(session);
}
