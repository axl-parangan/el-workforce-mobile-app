import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Stack, useLocalSearchParams, useRouter } from 'expo-router';
import { useState } from 'react';

import {
  Banner,
  Body,
  Button,
  Card,
  Heading,
  ListCard,
  ListRow,
  QueryState,
  Screen,
  SectionHeader,
  StatusBadge,
} from '@/components/ui';
import { Capability, useCan, useRolePath } from '@/features/auth/capabilities';
import { useNetworkStatus } from '@/hooks/use-network-status';

import { buildDraft } from '../api';
import { InvoicingGate } from '../components/invoicing-gate';
import {
  blockerSummary,
  describeDiffers,
  describeInvoicingError,
  managerName,
  periodLabel,
  rowBadge,
  runLabel,
  UNBILLABLE_LABELS,
} from '../format';
import { invoicingKeys, usePeriodBilling } from '../hooks';
import type { PeriodRow } from '../schemas';

/** One period: a row per client and Client Manager, and the groups that can't be invoiced. */
export function PeriodBillingScreen() {
  return (
    <InvoicingGate>
      <Period />
    </InvoicingGate>
  );
}

const rowKey = (row: PeriodRow) => `${row.client.id}-${row.client_manager?.id ?? 'none'}`;

function Period() {
  const { start = '' } = useLocalSearchParams<{ start: string }>();
  const router = useRouter();
  const to = useRolePath();
  const can = useCan();
  const queryClient = useQueryClient();
  const { isOnline } = useNetworkStatus();
  const offline = isOnline === false;
  const query = usePeriodBilling(start);
  const view = query.data;
  const [error, setError] = useState<unknown>(null);

  const build = useMutation({
    mutationFn: (row: PeriodRow) =>
      buildDraft({
        clientId: row.client.id,
        clientManagerId: row.client_manager?.id ?? null,
        periodStart: start,
      }),
    onMutate: () => setError(null),
    onSuccess: async (invoice) => {
      queryClient.setQueryData(invoicingKeys.invoice(invoice.id), invoice);
      await queryClient.invalidateQueries({ queryKey: invoicingKeys.all });
      router.push(to(`/invoicing/invoices/${invoice.id}`));
    },
    onError: setError,
  });

  return (
    <Screen refreshing={query.isRefetching} onRefresh={() => void query.refetch()}>
      <Stack.Screen
        options={{ title: view ? `Invoicing ${view.period_start}` : 'Period invoicing' }}
      />
      <QueryState
        isLoading={query.isPending}
        error={query.error ? describeInvoicingError(query.error) : null}
      />
      {offline ? (
        <Banner tone="warning" testID="invoicing-offline">
          Invoicing needs an internet connection.
        </Banner>
      ) : null}
      {error ? (
        <Banner tone="danger" testID="invoicing-error">
          {describeInvoicingError(error)}
        </Banner>
      ) : null}
      {view ? (
        <>
          <Card testID="period-header">
            <Heading>{periodLabel(view.period_start, view.period_end)}</Heading>
            <Body muted testID="period-run">
              Payroll: {runLabel(view.run?.status)}
            </Body>
            {view.run?.status !== 'approved' && view.run?.status !== 'paid' ? (
              <Body muted>An invoice can be issued once the period’s payroll run is approved.</Body>
            ) : null}
          </Card>

          <SectionHeader>Clients and Client Managers</SectionHeader>
          {view.rows.length === 0 ? (
            <Body muted testID="period-no-rows">
              Nothing to invoice in this period.
            </Body>
          ) : (
            view.rows.map((row) => {
              const badge = rowBadge(row);
              const total = row.invoice ? row.invoice.totals : row.hours_in_period;
              return (
                <Card key={rowKey(row)} testID={`row-${rowKey(row)}`}>
                  <ListRow
                    testID={`open-${rowKey(row)}`}
                    title={row.client.name}
                    subtitle={managerName(row)}
                    chevron={Boolean(row.invoice)}
                    onPress={
                      row.invoice
                        ? () => router.push(to(`/invoicing/invoices/${row.invoice!.id}`))
                        : undefined
                    }
                    right={
                      <StatusBadge
                        label={badge.label}
                        tone={badge.tone}
                        testID={`badge-${rowKey(row)}`}
                      />
                    }
                  />
                  <Body testID={`hours-${rowKey(row)}`}>
                    {total.total_hours} h {row.invoice ? 'on the invoice' : 'in the period'}
                  </Body>
                  <Body muted testID={`blocks-${rowKey(row)}`}>
                    {row.invoice_state === 'issued'
                      ? row.invoice?.differs
                        ? `Differs: ${describeDiffers(row.invoice.differs_reasons)}. Credit it and make a new one.`
                        : 'Issued.'
                      : blockerSummary(row.blockers)}
                  </Body>
                  {row.invoice_state === 'none' && can(Capability.invoicingManage) ? (
                    <Button
                      compact
                      label="Build draft"
                      testID={`build-${rowKey(row)}`}
                      disabled={offline}
                      busy={build.isPending && build.variables === row}
                      onPress={() => build.mutate(row)}
                    />
                  ) : null}
                </Card>
              );
            })
          )}

          {view.unbillable.length ? (
            <>
              <SectionHeader>Can’t be invoiced</SectionHeader>
              <ListCard testID="unbillable">
                {view.unbillable.map((group) => (
                  <ListRow
                    key={`${group.job_id}-${group.client_manager?.id ?? 'none'}-${group.reason}`}
                    testID={`unbillable-${group.job_number}`}
                    title={`${group.job_number} · ${group.client_name || 'No client'}`}
                    subtitle={`${UNBILLABLE_LABELS[group.reason] ?? group.reason}: ${group.fix}`}
                    right={<Body muted>{group.totals.total_hours} h</Body>}
                  />
                ))}
              </ListCard>
              <Body muted>These never hold back the invoices above.</Body>
            </>
          ) : null}
        </>
      ) : null}
    </Screen>
  );
}
