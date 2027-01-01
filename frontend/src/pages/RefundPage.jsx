import { Card } from '../components/Card.jsx';
import { EmptyState } from '../components/EmptyState.jsx';

export function RefundPage() {
  return (
    <>
      <h1>Request refund</h1>
      <Card subtitle="Shell preview — the order, product, and unit picker will be wired next.">
        <EmptyState
          title="No order selected"
          description="Select an order, product group, and single unit to preview eligibility."
        />
      </Card>
    </>
  );
}
