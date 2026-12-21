import { Banner, Body, Button, Card, Heading, StatusBadge } from '@/components/ui';
import { useRolePath } from '@/features/auth/capabilities';

import {
  describeBlocker,
  describeDiffers,
  describeStale,
  kindLabel,
  managerName,
  periodLabel,
  runLabel,
} from '../format';
import type { InvoiceDetail } from '../schemas';
import { useRouter } from 'expo-router';

/** The header: number (or DRAFT), client, manager, period, status and the payroll run. */
export function InvoiceHeader({ invoice }: { invoice: InvoiceDetail }) {
  const router = useRouter();
  const to = useRolePath();
  const tone =
    invoice.status === 'issued' ? 'success' : invoice.status === 'credited' ? 'neutral' : 'warning';
  return (
    <Card testID="invoice-header">
      <Heading>{invoice.number ?? 'DRAFT'}</Heading>
      <StatusBadge
        label={kindLabel(invoice)}
        tone={invoice.kind === 'credit_note' ? 'info' : tone}
        testID="invoice-status"
      />
      <Body testID="invoice-client">
        {invoice.client.name} · {managerName(invoice)}
      </Body>
      <Body muted>{periodLabel(invoice.period_start, invoice.period_end)}</Body>
      <Body muted testID="invoice-run">
        Payroll: {runLabel(invoice.payroll_run?.status)}
      </Body>
      {invoice.credited_by ? (
        <>
          <Body testID="credited-by">
            Credited by {invoice.credited_by.number}: {invoice.credited_by.reason}
          </Body>
          <Button
            compact
            variant="secondary"
            label={`Open ${invoice.credited_by.number}`}
            testID="open-credit-note"
            onPress={() => router.push(to(`/invoicing/invoices/${invoice.credited_by!.id}`))}
          />
        </>
      ) : null}
      {invoice.credits ? (
        <>
          <Body testID="credits">Credits {invoice.credits.number}</Body>
          {invoice.credit_reason ? <Body muted>Reason: {invoice.credit_reason}</Body> : null}
          <Button
            compact
            variant="secondary"
            label={`Open ${invoice.credits.number}`}
            testID="open-original"
            onPress={() => router.push(to(`/invoicing/invoices/${invoice.credits!.id}`))}
          />
        </>
      ) : null}
    </Card>
  );
}

/** What blocks a draft, or why an issued invoice differs from the current hours. */
export function InvoiceProblems({ invoice }: { invoice: InvoiceDetail }) {
  if (invoice.status === 'draft' && invoice.kind === 'invoice') {
    return (
      <Card testID="blockers">
        <Heading>{invoice.can_issue ? 'Ready to issue' : 'Not ready to issue'}</Heading>
        {invoice.state === 'stale' ? (
          <Banner tone="warning" testID="draft-stale">
            This draft is out of date ({describeStale(invoice.state_reasons)}). Refresh it.
          </Banner>
        ) : null}
        {invoice.blockers.length === 0 ? (
          <Body muted>Nothing blocks issuing.</Body>
        ) : (
          invoice.blockers.map((blocker, index) => (
            <Body key={`${blocker.code}-${index}`} testID={`blocker-${blocker.code}`}>
              • {describeBlocker(blocker)}
            </Body>
          ))
        )}
      </Card>
    );
  }
  if (invoice.differs) {
    return (
      <Banner tone="warning" testID="differs">
        This invoice differs from the current hours: {describeDiffers(invoice.differs_reasons)}. It
        keeps its own copy. To fix it, credit it and make a new one.
      </Banner>
    );
  }
  return null;
}
