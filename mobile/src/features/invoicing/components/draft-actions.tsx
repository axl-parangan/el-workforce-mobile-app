import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useRouter } from 'expo-router';
import { useState } from 'react';

import { Banner, Body, Button } from '@/components/ui';
import { useRolePath } from '@/features/auth/capabilities';
import { useNetworkStatus } from '@/hooks/use-network-status';
import { confirmAction } from '@/lib/confirm';

import { discardDraft, refreshDraft } from '../api';
import { describeInvoicingError, periodLabel } from '../format';
import { invoicingKeys } from '../hooks';
import type { InvoiceDetail } from '../schemas';

/** Admins: refresh a draft from the current sign-offs, or discard it (after a confirmation). */
export function DraftActions({ invoice }: { invoice: InvoiceDetail }) {
  const router = useRouter();
  const to = useRolePath();
  const queryClient = useQueryClient();
  const { isOnline } = useNetworkStatus();
  const offline = isOnline === false;
  const [error, setError] = useState<unknown>(null);

  const refresh = useMutation({
    mutationFn: () => refreshDraft(invoice.id),
    onMutate: () => setError(null),
    onSuccess: async (updated) => {
      queryClient.setQueryData(invoicingKeys.invoice(invoice.id), updated);
      await queryClient.invalidateQueries({ queryKey: invoicingKeys.all });
    },
    onError: setError,
  });
  const discard = useMutation({
    mutationFn: () => discardDraft(invoice.id),
    onMutate: () => setError(null),
    onSuccess: async () => {
      queryClient.removeQueries({ queryKey: invoicingKeys.invoice(invoice.id) });
      await queryClient.invalidateQueries({ queryKey: invoicingKeys.all });
      router.replace(to(`/invoicing/periods/${invoice.period_start}`));
    },
    onError: setError,
  });
  const busy = refresh.isPending || discard.isPending;

  async function confirmDiscard() {
    const ok = await confirmAction(
      'Discard this draft?',
      `${invoice.client.name} · ${invoice.client_manager?.name ?? 'No Client Manager'}\n${periodLabel(
        invoice.period_start,
        invoice.period_end,
      )}\n\nThe draft is deleted. Nothing was issued, so nothing else changes.`,
      'Discard',
    );
    if (ok) discard.mutate();
  }

  return (
    <>
      {error ? (
        <Banner tone="danger" testID="invoice-error">
          {describeInvoicingError(error)}
        </Banner>
      ) : null}
      {offline ? (
        <Body muted testID="invoicing-offline">
          Invoicing needs an internet connection.
        </Body>
      ) : null}
      <Button
        label="Refresh draft"
        variant="secondary"
        testID="draft-refresh"
        disabled={offline}
        busy={refresh.isPending}
        onPress={() => refresh.mutate()}
      />
      <Button
        label="Discard draft"
        variant="danger"
        testID="draft-discard"
        disabled={offline || busy}
        busy={discard.isPending}
        onPress={() => void confirmDiscard()}
      />
    </>
  );
}
