import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { Switch, View } from 'react-native';

import { describeReissueRefusal } from '@/api/error-messages';
import { Banner, Body, Button, Card, Heading, TextField } from '@/components/ui';
import { Capability, useCan, useRolePath } from '@/features/auth/capabilities';
import { useNetworkStatus } from '@/hooks/use-network-status';
import { confirmAction } from '@/lib/confirm';
import { useRouter } from 'expo-router';

import { creditInvoice } from '../api';
import { describeInvoicingError, managerName, periodLabel } from '../format';
import { invoicingKeys } from '../hooks';
import type { CreditResult, InvoiceDetail } from '../schemas';

/** Admins: credit an issued invoice in full. A reason is required; "Make a new draft" is on. */
export function CreditSection({
  invoice,
  onCredited,
}: {
  invoice: InvoiceDetail;
  onCredited: (result: CreditResult) => void;
}) {
  const queryClient = useQueryClient();
  const { isOnline } = useNetworkStatus();
  const offline = isOnline === false;
  const [reason, setReason] = useState('');
  const [reissue, setReissue] = useState(true);
  const [error, setError] = useState<unknown>(null);

  const credit = useMutation({
    mutationFn: () => creditInvoice(invoice.id, { reason: reason.trim(), reissue }),
    onMutate: () => setError(null),
    onSuccess: async (result) => {
      queryClient.setQueryData(invoicingKeys.invoice(result.credited.id), result.credited);
      queryClient.setQueryData(invoicingKeys.invoice(result.credit_note.id), result.credit_note);
      if (result.draft) {
        queryClient.setQueryData(invoicingKeys.invoice(result.draft.id), result.draft);
      }
      onCredited(result);
      await queryClient.invalidateQueries({ queryKey: invoicingKeys.all });
    },
    onError: setError,
  });

  async function confirmCredit() {
    const ok = await confirmAction(
      `Credit ${invoice.number}?`,
      `${invoice.client.name} · ${managerName(invoice)}\n${periodLabel(
        invoice.period_start,
        invoice.period_end,
      )}\n\nThe whole invoice (${invoice.total.total_hours} h) is cancelled by a credit note.\nReason: ${reason.trim()}\n${
        reissue ? 'A new draft will be made.' : 'No new draft will be made.'
      }`,
      'Credit',
    );
    if (ok) credit.mutate();
  }

  return (
    <Card testID="credit-section">
      <Heading>Credit this invoice</Heading>
      <Body muted>
        An issued invoice never changes. A mistake is fixed with a credit note for the whole
        invoice, then a new invoice.
      </Body>
      {error ? (
        <Banner tone="danger" testID="credit-error">
          {describeInvoicingError(error)}
        </Banner>
      ) : null}
      <TextField
        label="Why is it credited?"
        testID="credit-reason"
        value={reason}
        onChangeText={setReason}
        multiline
      />
      <View style={{ flexDirection: 'row', alignItems: 'center', gap: 12 }}>
        <Switch testID="reissue-switch" value={reissue} onValueChange={setReissue} />
        <Body>Make a new draft</Body>
      </View>
      <Button
        label="Credit invoice"
        variant="danger"
        testID="invoice-credit"
        disabled={offline || !reason.trim()}
        busy={credit.isPending}
        onPress={() => void confirmCredit()}
      />
    </Card>
  );
}

/** What crediting produced: the credit note, and the new draft or why there isn't one. */
export function CreditResultCard({ result }: { result: CreditResult }) {
  const router = useRouter();
  const to = useRolePath();
  const can = useCan();
  const refusal = describeReissueRefusal(result.refusal);
  return (
    <Card testID="credit-result">
      <Heading>Credited</Heading>
      <Banner tone="success" testID="credit-number">
        Credit note {result.credit_note.number} created.
      </Banner>
      <Button
        compact
        variant="secondary"
        label={`Open ${result.credit_note.number}`}
        testID="open-new-credit-note"
        onPress={() => router.push(to(`/invoicing/invoices/${result.credit_note.id}`))}
      />
      {result.draft ? (
        <>
          <Body testID="credit-new-draft">A new draft was made.</Body>
          <Button
            compact
            label="Open the new draft"
            testID="open-new-draft"
            onPress={() => router.push(to(`/invoicing/invoices/${result.draft!.id}`))}
          />
        </>
      ) : null}
      {refusal ? (
        <Banner tone="warning" testID="credit-refusal">
          {refusal}
        </Banner>
      ) : null}
      {!result.draft && !refusal ? (
        <Body muted testID="credit-no-draft">
          No new draft was made.
          {can(Capability.invoicingManage)
            ? ' Build one from the period when the hours are fixed.'
            : ''}
        </Body>
      ) : null}
    </Card>
  );
}
