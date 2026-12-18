import { Stack, useLocalSearchParams } from 'expo-router';
import { useState } from 'react';

import { Banner, Body, Card, Heading, QueryState, Screen, SectionHeader } from '@/components/ui';
import { Capability, useCan } from '@/features/auth/capabilities';
import { useNetworkStatus } from '@/hooks/use-network-status';

import { CreditResultCard, CreditSection } from '../components/credit-section';
import { DraftActions } from '../components/draft-actions';
import { ExportButton } from '../components/export-button';
import { IssueSection } from '../components/issue-section';
import { InvoiceHeader, InvoiceProblems } from '../components/invoice-status';
import { JobSection } from '../components/invoice-lines';
import { InvoicingGate } from '../components/invoicing-gate';
import { describeInvoicingError } from '../format';
import { useInvoice } from '../hooks';
import type { CreditResult, InvoiceDetail } from '../schemas';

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
  // The result outlives the invoice's own state: once credited, the credit section is gone.
  const [credited, setCredited] = useState<CreditResult | null>(null);
  const { isOnline } = useNetworkStatus();
  return (
    <Screen refreshing={query.isRefetching} onRefresh={() => void query.refetch()}>
      <Stack.Screen options={{ title: invoice?.number ?? 'Draft invoice' }} />
      <QueryState
        isLoading={query.isPending}
        error={query.error ? describeInvoicingError(query.error) : null}
      />
      {isOnline === false ? (
        <Banner tone="warning" testID="invoicing-offline">
          Invoicing needs an internet connection.
        </Banner>
      ) : null}
      {credited ? <CreditResultCard result={credited} /> : null}
      {invoice ? <Body_ invoice={invoice} onCredited={setCredited} /> : null}
    </Screen>
  );
}

function Body_({
  invoice,
  onCredited,
}: {
  invoice: InvoiceDetail;
  onCredited: (result: CreditResult) => void;
}) {
  const can = useCan();
  const manage = can(Capability.invoicingManage);
  const draft = invoice.kind === 'invoice' && invoice.status === 'draft';
  const creditable = invoice.kind === 'invoice' && invoice.status === 'issued';
  return (
    <>
      <InvoiceHeader invoice={invoice} />
      <InvoiceProblems invoice={invoice} />
      {draft && manage ? (
        <>
          <IssueSection invoice={invoice} />
          <DraftActions invoice={invoice} />
        </>
      ) : null}
      {creditable && manage ? <CreditSection invoice={invoice} onCredited={onCredited} /> : null}
      <ExportButton invoiceId={invoice.id} />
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
