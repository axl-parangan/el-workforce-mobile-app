import { ComingSoonCard } from '@/components/coming-soon';
import { Card, EmptyState, KeyValue, Screen, SectionHeader } from '@/components/ui';

/**
 * Placeholder: there is no invoicing backend. No invoice numbers, amounts,
 * statuses or balances are shown.
 */
export function InvoicingScreen() {
  return (
    <Screen>
      <ComingSoonCard
        testID="invoicing-coming-soon"
        title="Invoicing"
        message="Invoices to clients, with their status, will appear here when invoicing is added to EL WorkForce."
      />
      <SectionHeader>Invoices</SectionHeader>
      <EmptyState
        testID="invoicing-empty"
        title="No invoices"
        message="Invoicing is not yet available."
      />
      <Card>
        <KeyValue label="Outstanding balance" value="—" testID="invoicing-balance" />
      </Card>
    </Screen>
  );
}
