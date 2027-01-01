import { Card } from '../components/Card.jsx';
import { EmptyState } from '../components/EmptyState.jsx';

export function RefundsPage() {
  return (
    <>
      <h1>My refunds</h1>
      <Card subtitle="Shell preview — refund history and appeal actions will be wired next.">
        <EmptyState
          title="No refund records loaded"
          description="Approved, pending, and rejected demo refunds will appear here."
        />
      </Card>
    </>
  );
}
