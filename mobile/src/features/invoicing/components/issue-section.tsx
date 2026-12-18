import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import { Banner, Body, Button, Card, Heading } from '@/components/ui';
import { useNetworkStatus } from '@/hooks/use-network-status';
import { confirmAction } from '@/lib/confirm';

import { issueInvoice } from '../api';
import { describeBlocker, describeInvoicingError, managerName, periodLabel } from '../format';
import { invoicingKeys } from '../hooks';
import type { InvoiceDetail } from '../schemas';

/**
 * Admins: issue a draft. Disabled with the reasons while the server says it can't be issued; the
 * server still decides, so a refusal after the confirmation (the state changed meanwhile) is shown.
 */
export function IssueSection({ invoice }: { invoice: InvoiceDetail }) {
  const queryClient = useQueryClient();
  const { isOnline } = useNetworkStatus();
  const offline = isOnline === false;
  const [error, setError] = useState<unknown>(null);
  const [issuedNumber, setIssuedNumber] = useState<string | null>(null);

  const issue = useMutation({
    mutationFn: () => issueInvoice(invoice.id),
    onMutate: () => setError(null),
    onSuccess: async (issued) => {
      queryClient.setQueryData(invoicingKeys.invoice(invoice.id), issued);
      setIssuedNumber(issued.number);
      await queryClient.invalidateQueries({ queryKey: invoicingKeys.all });
    },
    onError: async (e) => {
      setError(e);
      await queryClient.invalidateQueries({ queryKey: invoicingKeys.invoice(invoice.id) });
    },
  });

  async function confirmIssue() {
    const ok = await confirmAction(
      'Issue this invoice?',
      `${invoice.client.name} · ${managerName(invoice)}\n${periodLabel(
        invoice.period_start,
        invoice.period_end,
      )}\n\nTotal ${invoice.total.total_hours} h in ${invoice.total.session_count ?? 0} lines.\n\nA number will be assigned and the invoice can’t be changed afterwards; mistakes are fixed with a credit note.`,
      'Issue',
    );
    if (ok) issue.mutate();
  }

  return (
    <Card testID="issue-section">
      <Heading>Issue</Heading>
      {issuedNumber ? (
        <Banner tone="success" testID="issued-notice">
          Issued as {issuedNumber}.
        </Banner>
      ) : null}
      {error ? (
        <Banner tone="danger" testID="issue-error">
          {describeInvoicingError(error)}
        </Banner>
      ) : null}
      {!invoice.can_issue ? (
        <>
          <Body muted>It can’t be issued yet:</Body>
          {invoice.blockers.map((blocker, index) => (
            <Body key={`${blocker.code}-${index}`} muted testID={`issue-reason-${blocker.code}`}>
              • {describeBlocker(blocker)}
            </Body>
          ))}
        </>
      ) : (
        <Body muted>A number is assigned when it is issued. After that it can’t be changed.</Body>
      )}
      <Button
        label="Issue invoice"
        testID="invoice-issue"
        disabled={!invoice.can_issue || offline}
        busy={issue.isPending}
        onPress={() => void confirmIssue()}
      />
    </Card>
  );
}
