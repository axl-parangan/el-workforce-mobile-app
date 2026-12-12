import { useRouter } from 'expo-router';
import { useState } from 'react';

import { Body, Button, ListCard, ListRow, QueryState, Screen, StatusBadge } from '@/components/ui';
import { useRolePath } from '@/features/auth/capabilities';

import { PayrollGate } from '../components/payroll-gate';
import { describePayrollError, periodLabel } from '../format';
import { usePeriods } from '../hooks';
import { RUN_STATUS_LABELS, type PayPeriodRow } from '../schemas';

const DAY_MS = 24 * 3600 * 1000;

function shift(date: string, days: number): string {
  return new Date(Date.parse(`${date}T12:00:00Z`) + days * DAY_MS).toISOString().slice(0, 10);
}

/** Pay periods around today (or a chosen date), each with its run's status. */
export function PayrollPeriodsScreen() {
  return (
    <PayrollGate>
      <Periods />
    </PayrollGate>
  );
}

function Periods() {
  const router = useRouter();
  const to = useRolePath();
  const [around, setAround] = useState<string | undefined>(undefined);
  const query = usePeriods(around);
  const periods = query.data?.results ?? [];
  const centre = around ?? query.data?.today;

  function open(period: PayPeriodRow) {
    router.push(
      to(
        period.run
          ? `/payroll/runs/${period.run.id}`
          : `/payroll/preview?periodStart=${period.period_start}`,
      ),
    );
  }

  return (
    <Screen refreshing={query.isRefetching} onRefresh={() => void query.refetch()}>
      <QueryState
        isLoading={query.isPending}
        error={query.error ? describePayrollError(query.error) : null}
      />
      {periods.length ? (
        <ListCard testID="payroll-periods">
          {periods.map((period) => (
            <ListRow
              key={period.period_start}
              testID={`period-${period.period_start}`}
              title={periodLabel(period.period_start, period.period_end)}
              subtitle={
                !period.available && !period.run
                  ? 'Paid before payroll started in this app'
                  : period.is_current
                    ? 'Current period'
                    : period.has_ended
                      ? 'Ended'
                      : 'Upcoming'
              }
              // A period before the payroll start date has nothing to preview or create;
              // one that already has a run can still be opened.
              onPress={period.available || period.run ? () => open(period) : undefined}
              chevron={period.available || Boolean(period.run)}
              right={
                <StatusBadge
                  label={
                    period.run
                      ? RUN_STATUS_LABELS[period.run.status]
                      : period.available
                        ? 'No run'
                        : 'Not used'
                  }
                  tone={
                    period.run?.status === 'paid'
                      ? 'success'
                      : period.run?.status === 'approved'
                        ? 'info'
                        : period.run?.status === 'draft'
                          ? 'warning'
                          : 'neutral'
                  }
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
        Periods run Sunday to Saturday, two weeks at a time. Open a period without a run to see a
        preview; nothing is stored until you create a draft.
      </Body>
    </Screen>
  );
}
