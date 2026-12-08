import { Stack, useLocalSearchParams } from 'expo-router';

import {
  Banner,
  Body,
  Card,
  Heading,
  QueryState,
  Screen,
  SectionHeader,
  StatusBadge,
} from '@/components/ui';
import { formatDateTime } from '@/lib/company-time';

import { PayrollGate } from '../components/payroll-gate';
import { PayrollSummary } from '../components/payroll-summary';
import { ExportButtons, RunActions } from '../components/run-actions';
import { RunHistory } from '../components/run-history';
import { describePayrollError, periodLabel } from '../format';
import { useRun } from '../hooks';
import { RUN_STATUS_LABELS, type RunDetail } from '../schemas';

export function PayrollRunScreen() {
  return (
    <PayrollGate>
      <Run />
    </PayrollGate>
  );
}

function Run() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const query = useRun(Number(id));
  const run = query.data;
  return (
    <Screen refreshing={query.isRefetching} onRefresh={() => void query.refetch()}>
      <Stack.Screen options={{ title: run ? `Payroll ${run.period_start}` : 'Payroll run' }} />
      <QueryState
        isLoading={query.isPending}
        error={query.error ? describePayrollError(query.error) : null}
      />
      {run ? <RunBody run={run} /> : null}
    </Screen>
  );
}

function RunBody({ run }: { run: RunDetail }) {
  return (
    <>
      <Card testID="payroll-run-header">
        <Heading>{periodLabel(run.period_start, run.period_end)}</Heading>
        <StatusBadge
          label={RUN_STATUS_LABELS[run.status]}
          tone={run.status === 'paid' ? 'success' : run.status === 'draft' ? 'warning' : 'info'}
          testID="payroll-run-status"
        />
        {run.approved_by && run.approved_at ? (
          <Body muted>
            Approved by {run.approved_by.name} · {formatDateTime(run.approved_at)}
          </Body>
        ) : null}
        {run.paid_at ? <Body muted>Paid · {formatDateTime(run.paid_at)}</Body> : null}
        {run.status === 'draft' ? (
          <Body muted>
            A draft is not final. It can be approved from {formatDateTime(run.approvable_from)}.
          </Body>
        ) : null}
      </Card>
      {run.status === 'cancelled' ? (
        <Banner tone="info">This run was cancelled and pays nothing.</Banner>
      ) : null}
      <RunActions run={run} />
      <PayrollSummary summary={run} />
      <SectionHeader>Export</SectionHeader>
      <ExportButtons run={run} />
      <RunHistory events={run.events} />
    </>
  );
}
