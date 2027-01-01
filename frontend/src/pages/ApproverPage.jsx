import { Card } from '../components/Card.jsx';
import { EmptyState } from '../components/EmptyState.jsx';

export function ApproverPage() {
  return (
    <>
      <h1>Pending refunds</h1>
      <Card subtitle="Shell preview — pending approvals and decision actions will be wired next.">
        <EmptyState
          title="No pending refunds loaded"
          description="Refund requests requiring human review will appear in this queue."
        />
      </Card>
    </>
  );
}
