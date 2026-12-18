import { useRouter } from 'expo-router';
import { useState } from 'react';

import { Body, Button, ListCard, ListRow, QueryState, Screen, StatusBadge } from '@/components/ui';
import { useRolePath } from '@/features/auth/capabilities';

import { InvoicingGate } from '../components/invoicing-gate';
import { describeInvoicingError, periodLabel, runLabel } from '../format';
import { usePeriods } from '../hooks';
import type { InvoicingPeriod } from '../schemas';

const DAY_MS = 24 * 3600 * 1000;

function shift(date: string, days: number): string {
  return new Date(Date.parse(`${date}T12:00:00Z`) + days * DAY_MS).toISOString().slice(0, 10);
}

/** Pay periods, newest first, with their payroll run and how many invoices they hold. */
export function InvoicingPeriodsScreen() {
  return (
    <InvoicingGate>
      <Periods />
    </InvoicingGate>
  );
}

function plural(count: number, one: string, many: string): string {
  return `${count} ${count === 1 ? one : many}`;
}

function Periods() {
  const router = useRouter();
  const to = useRolePath();
  const [around, setAround] = useState<string | undefined>(undefined);
  const query = usePeriods(around);
  // The server lists oldest first; the screen shows the newest period first.
  const periods = [...(query.data?.results ?? [])].reverse();
  const centre = around ?? query.data?.today;

  function open(period: InvoicingPeriod) {
    router.push(to(`/invoicing/periods/${period.period_start}`));
  }

  return (
    <Screen refreshing={query.isRefetching} onRefresh={() => void query.refetch()}>
      <QueryState
        isLoading={query.isPending}
        error={query.error ? describeInvoicingError(query.error) : null}
      />
      {periods.length ? (
        <ListCard testID="invoicing-periods">
          {periods.map((period) => (
            <ListRow
              key={period.period_start}
              testID={`period-${period.period_start}`}
              title={periodLabel(period.period_start, period.period_end)}
              subtitle={
                period.available
                  ? `Payroll: ${runLabel(period.run?.status)} · ${plural(
                      period.invoices.draft,
                      'draft',
                      'drafts',
                    )} · ${plural(period.invoices.issued, 'issued', 'issued')}`
                  : 'Paid before payroll started in this app'
              }
              onPress={period.available ? () => open(period) : undefined}
              chevron={period.available}
              right={
                <StatusBadge
                  label={period.is_current ? 'Current' : period.has_ended ? 'Ended' : 'Upcoming'}
                  tone={period.is_current ? 'info' : 'neutral'}
                />
              }
            />
          ))}
        </ListCard>
      ) : null}
      {centre ? (
        <>
          <Button
            compact
            variant="secondary"
            label="Earlier periods"
            testID="periods-earlier"
            onPress={() => setAround(shift(centre, -84))}
          />
          <Button
            compact
            variant="secondary"
            label="Later periods"
            testID="periods-later"
            onPress={() => setAround(shift(centre, 84))}
          />
        </>
      ) : null}
      <Body muted>
        An invoice covers one client and Client Manager for one pay period, built from the job
        sign-offs. Invoices show hours only.
      </Body>
    </Screen>
  );
}
