import { useState } from 'react';
import { NavLink, useNavigate } from 'react-router-dom';
import { LogOut, Menu, MessageSquare, ReceiptText, RotateCcw, X } from 'lucide-react';
import { apiRequest, clearCsrfToken } from '../api/client.js';
import { DemoBanner } from '../components/DemoBanner.jsx';

export function CustomerLayout({ session, children }) {
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [loggingOut, setLoggingOut] = useState(false);
  const navigate = useNavigate();

  async function handleLogout() {
    setLoggingOut(true);
    try {
      await apiRequest('/api/customer/logout', {
        method: 'POST',
        scope: 'customer',
        skipAuthRedirect: true,
      });
    } catch {
      // Clear local CSRF state even if the session was already expired.
    } finally {
      clearCsrfToken('customer');
      setLoggingOut(false);
      navigate('/login', { replace: true });
    }
  }

  return (
    <div className="app-shell">
      <header className="mobile-bar">
        <span className="sidebar-title">Customer support</span>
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

      <aside className={`sidebar${drawerOpen ? ' open' : ''}`} aria-label="Customer navigation">
        <div className="sidebar-brand">
          <span className="sidebar-title">Customer support</span>
          <span className="sidebar-subtitle">Demo store portal</span>
        </div>

        <nav className="sidebar-nav">
          <NavLink to="/chat" className="nav-link" onClick={() => setDrawerOpen(false)}>
            <MessageSquare size={18} aria-hidden="true" />
            <span>Chat</span>
          </NavLink>
          <NavLink to="/refund" className="nav-link" onClick={() => setDrawerOpen(false)}>
            <RotateCcw size={18} aria-hidden="true" />
            <span>Request refund</span>
          </NavLink>
          <NavLink to="/refunds" className="nav-link" onClick={() => setDrawerOpen(false)}>
            <ReceiptText size={18} aria-hidden="true" />
            <span>My refunds</span>
          </NavLink>
        </nav>

        <div className="sidebar-footer">
          {session?.id_short && (
            <span className="sidebar-account">Account {session.id_short}</span>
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
