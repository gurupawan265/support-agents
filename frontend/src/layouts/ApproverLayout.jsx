import { useState } from 'react';
import { NavLink, useNavigate } from 'react-router-dom';
import { LifeBuoy, LogOut, Menu, ShieldCheck, X } from 'lucide-react';
import { apiRequest, clearCsrfToken } from '../api/client.js';
import { DemoBanner } from '../components/DemoBanner.jsx';

export function ApproverLayout({ session, children }) {
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [loggingOut, setLoggingOut] = useState(false);
  const navigate = useNavigate();

  async function handleLogout() {
    setLoggingOut(true);
    try {
      await apiRequest('/api/approver/logout', {
        method: 'POST',
        scope: 'approver',
        skipAuthRedirect: true,
      });
    } catch {
      // Clear in-memory CSRF state even if the session has already ended.
    } finally {
      clearCsrfToken('approver');
      setLoggingOut(false);
      navigate('/approver/login', { replace: true });
    }
  }

  return (
    <div className="app-shell">
      <header className="mobile-bar">
        <span className="sidebar-title">Approver console</span>
        <button
          type="button"
          className="mobile-menu-btn"
          aria-label={drawerOpen ? 'Close navigation menu' : 'Open navigation menu'}
          aria-expanded={drawerOpen}
          onClick={() => setDrawerOpen((prev) => !prev)}
        >
          {drawerOpen ? <X size={18} aria-hidden="true" /> : <Menu size={18} aria-hidden="true" />}
        </button>
      </header>

      <div
        className={`drawer-backdrop${drawerOpen ? ' open' : ''}`}
        onClick={() => setDrawerOpen(false)}
        aria-hidden="true"
      />

      <aside className={`sidebar${drawerOpen ? ' open' : ''}`} aria-label="Approver navigation">
        <div className="sidebar-brand">
          <span className="sidebar-title">Approver console</span>
          <span className="sidebar-subtitle">Refunds and tickets</span>
        </div>

        <nav className="sidebar-nav">
          <NavLink to="/approver" end className="nav-link" onClick={() => setDrawerOpen(false)}>
            <ShieldCheck size={18} aria-hidden="true" />
            <span>Pending refunds</span>
          </NavLink>
          <NavLink to="/approver/tickets" className="nav-link" onClick={() => setDrawerOpen(false)}>
            <LifeBuoy size={18} aria-hidden="true" />
            <span>Support tickets</span>
          </NavLink>
        </nav>

        <div className="sidebar-footer">
          {session?.username && (
            <span className="sidebar-account">Signed in as {session.username}</span>
          )}
          <button
            type="button"
            className="nav-link"
            onClick={handleLogout}
            disabled={loggingOut}
          >
            <LogOut size={18} aria-hidden="true" />
            <span>{loggingOut ? 'Logging out...' : 'Log out'}</span>
          </button>
        </div>
      </aside>

      <div className="main-column">
        <main className="main-content">
          <DemoBanner
            demoDate={session?.demo_today || '1 Sep 2018'}
            fxRate={session?.fx_rate || '16'}
            mockMode={Boolean(session?.mock_mode)}
          />
          {children}
        </main>
      </div>
    </div>
  );
}
