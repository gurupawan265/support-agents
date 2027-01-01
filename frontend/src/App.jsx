import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';
import { ProtectedRoute } from './components/ProtectedRoute.jsx';
import { ApproverLayout } from './layouts/ApproverLayout.jsx';
import { CustomerLayout } from './layouts/CustomerLayout.jsx';
import { ApproverLoginPage } from './pages/ApproverLoginPage.jsx';
import { ApproverPage } from './pages/ApproverPage.jsx';
import { ChatPage } from './pages/ChatPage.jsx';
import { LoginPage } from './pages/LoginPage.jsx';
import { NotFoundPage } from './pages/NotFoundPage.jsx';
import { RefundPage } from './pages/RefundPage.jsx';
import { RefundsPage } from './pages/RefundsPage.jsx';
import { TicketsPage } from './pages/TicketsPage.jsx';

export function App() {
  return (
    <BrowserRouter basename="/app">
      <Routes>
        <Route path="/" element={<Navigate to="/chat" replace />} />
        <Route path="/login" element={<LoginPage />} />
        <Route path="/approver/login" element={<ApproverLoginPage />} />

        <Route
          path="/chat"
          element={
            <ProtectedRoute
              scope="customer"
              endpoint="/api/customer/session"
              loginPath="/login"
              render={(session) => (
                <CustomerLayout session={session}>
                  <ChatPage session={session} />
                </CustomerLayout>
              )}
            />
          }
        />
        <Route
          path="/refund"
          element={
            <ProtectedRoute
              scope="customer"
              endpoint="/api/customer/session"
              loginPath="/login"
              render={(session) => (
                <CustomerLayout session={session}>
                  <RefundPage session={session} />
                </CustomerLayout>
              )}
            />
          }
        />
        <Route
          path="/refunds"
          element={
            <ProtectedRoute
              scope="customer"
              endpoint="/api/customer/session"
              loginPath="/login"
              render={(session) => (
                <CustomerLayout session={session}>
                  <RefundsPage session={session} />
                </CustomerLayout>
              )}
            />
          }
        />

        <Route
          path="/approver"
          element={
            <ProtectedRoute
              scope="approver"
              endpoint="/api/approver/session"
              loginPath="/approver/login"
              render={(session) => (
                <ApproverLayout session={session}>
                  <ApproverPage session={session} />
                </ApproverLayout>
              )}
            />
          }
        />

        <Route
          path="/approver/tickets"
          element={
            <ProtectedRoute
              scope="approver"
              endpoint="/api/approver/session"
              loginPath="/approver/login"
              render={(session) => (
                <ApproverLayout session={session}>
                  <TicketsPage />
                </ApproverLayout>
              )}
            />
          }
        />

        <Route path="*" element={<NotFoundPage />} />
      </Routes>
    </BrowserRouter>
  );
}
