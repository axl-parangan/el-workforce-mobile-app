import { Stack, useLocalSearchParams } from 'expo-router';

import { Body, Card, Heading, QueryState, Screen, SectionHeader } from '@/components/ui';
import { Capability, useCan } from '@/features/auth/capabilities';

import { DraftActions } from '../components/draft-actions';
import { InvoiceHeader, InvoiceProblems } from '../components/invoice-status';
import { JobSection } from '../components/invoice-lines';
import { InvoicingGate } from '../components/invoicing-gate';
import { describeInvoicingError } from '../format';
import { useInvoice } from '../hooks';
import type { InvoiceDetail } from '../schemas';

/** One invoice, credit note or draft: header, problems, jobs with subtotals, lines and total. */
export function InvoiceDetailScreen() {
  return (
    <InvoicingGate>
      <Invoice />
    </InvoicingGate>
  );
}

function Invoice() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const query = useInvoice(Number(id));
  const invoice = query.data;
  return (
    <Screen refreshing={query.isRefetching} onRefresh={() => void query.refetch()}>
      <Stack.Screen options={{ title: invoice?.number ?? 'Draft invoice' }} />
      <QueryState
        isLoading={query.isPending}
        error={query.error ? describeInvoicingError(query.error) : null}
      />
      {invoice ? <Body_ invoice={invoice} /> : null}
    </Screen>
  );
}

function Body_({ invoice }: { invoice: InvoiceDetail }) {
  const can = useCan();
  const manage = can(Capability.invoicingManage);
  const draft = invoice.kind === 'invoice' && invoice.status === 'draft';
  return (
    <>
      <InvoiceHeader invoice={invoice} />
      <InvoiceProblems invoice={invoice} />
      {draft && manage ? <DraftActions invoice={invoice} /> : null}
      <SectionHeader>Jobs</SectionHeader>
      {invoice.jobs.length === 0 ? (
        <Body muted testID="invoice-no-lines">
          No lines yet: no job group of this manager is signed off.
        </Body>
      ) : (
        invoice.jobs.map((job) => <JobSection key={job.job_id} job={job} />)
      )}
      <Card testID="invoice-total">
        <Heading>Total</Heading>
        <Body>
          {invoice.total.session_count ?? 0} lines · Work {invoice.total.work_hours} h · Travel{' '}
          {invoice.total.travel_hours} h · Total {invoice.total.total_hours} h
        </Body>
        <Body muted>Lunch deducted {invoice.total.lunch_deducted_hours} h</Body>
      </Card>
    </>
  );
}
