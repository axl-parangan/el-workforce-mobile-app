import { Stack, useLocalSearchParams } from 'expo-router';
import { useState } from 'react';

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
import { PayrollSummary, type GroupFocus } from '../components/payroll-summary';
import { SignOffGateCard } from '../components/signoff-gate';
import { ExportButtons, RunActions } from '../components/run-actions';
import { RunHistory } from '../components/run-history';
import { describePayrollError, periodLabel } from '../format';
import { useRun } from '../hooks';
import { RUN_STATUS_LABELS, type RunDetail, type SignOffGroup } from '../schemas';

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
  const [refused, setRefused] = useState<SignOffGroup[] | null>(null);
  const [focus, setFocus] = useState<GroupFocus | null>(null);
  // The groups of a just-refused approval are fresher than the run's own data.
  const blocking = run.status === 'draft' ? (refused ?? run.signoff_gate?.blocking ?? []) : [];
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
      <RunActions run={run} onBlocked={setRefused} />
      <SignOffGateCard
        groups={run.signoff_gate?.applies || refused ? blocking : []}
        onGo={(group) =>
          setFocus({
            jobId: group.job_id,
            managerId: group.client_manager?.id ?? null,
            nonce: Date.now(),
          })
        }
      />
      <PayrollSummary summary={run} focus={focus} />
      <SectionHeader>Export</SectionHeader>
      <ExportButtons run={run} />
      <RunHistory events={run.events} />
    </>
  );
}
