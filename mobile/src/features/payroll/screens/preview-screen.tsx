import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useLocalSearchParams, useRouter } from 'expo-router';
import { useState } from 'react';

import { ApiError } from '@/api/errors';
import { Banner, Body, Button, QueryState, Screen } from '@/components/ui';
import { useRolePath } from '@/features/auth/capabilities';
import { useNetworkStatus } from '@/hooks/use-network-status';

import { createRun } from '../api';
import { PayrollGate } from '../components/payroll-gate';
import { PayrollSummary } from '../components/payroll-summary';
import { confirmAction } from '../components/run-actions';
import { describePayrollError, periodLabel, totalsLine } from '../format';
import { payrollKeys, usePreview } from '../hooks';

/** What a run for a period would hold now. Nothing is stored until a draft is created. */
export function PayrollPreviewScreen() {
  return (
    <PayrollGate>
      <Preview />
    </PayrollGate>
  );
}

function Preview() {
  const { periodStart = '' } = useLocalSearchParams<{ periodStart: string }>();
  const router = useRouter();
  const to = useRolePath();
  const queryClient = useQueryClient();
  const { isOnline } = useNetworkStatus();
  const query = usePreview(periodStart);
  const [error, setError] = useState<unknown>(null);
  const create = useMutation({
    mutationFn: () => createRun(periodStart),
    onMutate: () => setError(null),
    onSuccess: async (run) => {
      queryClient.setQueryData(payrollKeys.run(run.id), run);
      await queryClient.invalidateQueries({ queryKey: payrollKeys.all });
      router.replace(to(`/payroll/runs/${run.id}`));
    },
    onError: setError,
  });
  const preview = query.data;
  const existingId =
    error instanceof ApiError && error.code === 'payroll_run_exists'
      ? ((error.details as { run_id?: number } | undefined)?.run_id ?? null)
      : null;

  async function confirmCreate() {
    if (!preview) return;
    const ok = await confirmAction(
      'Create a draft payroll run?',
      `${periodLabel(preview.period_start, preview.period_end)}\nTotals: ${totalsLine(
        preview.totals,
      )}\n\nA draft is not final; you can regenerate or cancel it.`,
      'Create draft',
    );
    if (ok) create.mutate();
  }

  return (
    <Screen refreshing={query.isRefetching} onRefresh={() => void query.refetch()}>
      <Banner tone="info" testID="preview-banner">
        Preview of {periodStart}: nothing is stored.
      </Banner>
      <QueryState
        isLoading={query.isPending}
        error={query.error ? describePayrollError(query.error) : null}
      />
      {error ? (
        <Banner tone="danger" testID="payroll-action-error">
          {describePayrollError(error)}
        </Banner>
      ) : null}
      {existingId !== null ? (
        <Button
          label="Open the existing run"
          variant="secondary"
          testID="open-existing-run"
          onPress={() => router.replace(to(`/payroll/runs/${existingId}`))}
        />
      ) : null}
      {preview ? (
        <>
          {isOnline === false ? (
            <Body muted testID="payroll-offline">
              Payroll actions need an internet connection.
            </Body>
          ) : null}
          <Button
            label="Create draft"
            testID="payroll-create"
            disabled={isOnline === false}
            busy={create.isPending}
            onPress={() => void confirmCreate()}
          />
          <PayrollSummary summary={preview} />
        </>
      ) : null}
    </Screen>
  );
}
