import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { File, Paths } from 'expo-file-system';
import * as Sharing from 'expo-sharing';
import { Share } from 'react-native';
import { z } from 'zod';

import { ApiError } from '@/api/errors';
import { Banner, Body, Button, Card, Heading, TextField } from '@/components/ui';
import { useNetworkStatus } from '@/hooks/use-network-status';
import { confirmAction } from '@/lib/confirm';

import { exportRunCsv, reopenRun, runAction, type ExportKind, type RunAction } from '../api';
import { describePayrollError, totalsLine } from '../format';
import { payrollKeys } from '../hooks';
import { signoffGroupSchema, type RunDetail, type SignOffGroup } from '../schemas';

const ACTIONS: Record<
  RunAction,
  { label: string; title: string; explain: string; variant: 'primary' | 'secondary' | 'danger' }
> = {
  regenerate: {
    label: 'Regenerate',
    title: 'Regenerate this draft?',
    explain: 'Its lines are rebuilt from current attendance and rates.',
    variant: 'secondary',
  },
  approve: {
    label: 'Approve',
    title: 'Approve this payroll run?',
    explain: 'Its lines become read-only and their sessions can no longer be reviewed.',
    variant: 'primary',
  },
  'mark-paid': {
    label: 'Mark paid',
    title: 'Mark this run as paid?',
    explain: 'This is final: a paid run cannot be reopened.',
    variant: 'primary',
  },
  cancel: {
    label: 'Cancel draft',
    title: 'Cancel this draft?',
    explain: 'Its lines are deleted, so their sessions can be paid by a new run.',
    variant: 'danger',
  },
};

const BY_STATUS: Record<RunDetail['status'], RunAction[]> = {
  draft: ['approve', 'regenerate', 'cancel'],
  approved: ['mark-paid'],
  paid: [],
  cancelled: [],
};

/** The actions a run offers in its status, online only, each behind a confirmation. */
export function RunActions({
  run,
  onBlocked,
}: {
  run: RunDetail;
  /** The groups a refused approval (`job_signoff_required`) names. */
  onBlocked?: (groups: SignOffGroup[]) => void;
}) {
  const queryClient = useQueryClient();
  const { isOnline } = useNetworkStatus();
  const offline = isOnline === false;
  const [error, setError] = useState<unknown>(null);
  const [reason, setReason] = useState('');
  const [reopening, setReopening] = useState(false);

  async function refresh(updated: RunDetail) {
    queryClient.setQueryData(payrollKeys.run(run.id), updated);
    await queryClient.invalidateQueries({ queryKey: payrollKeys.all });
  }

  const action = useMutation({
    mutationFn: (name: RunAction) => runAction(run.id, name),
    onMutate: () => setError(null),
    onSuccess: refresh,
    onError: (e) => {
      setError(e);
      if (e instanceof ApiError && e.code === 'job_signoff_required') {
        const groups = z
          .array(signoffGroupSchema)
          .safeParse((e.details as { groups?: unknown } | undefined)?.groups);
        if (groups.success) onBlocked?.(groups.data);
      }
    },
  });
  const reopen = useMutation({
    mutationFn: () => reopenRun(run.id, reason.trim()),
    onMutate: () => setError(null),
    onSuccess: async (updated) => {
      setReopening(false);
      setReason('');
      await refresh(updated);
    },
    onError: setError,
  });

  async function perform(name: RunAction) {
    const spec = ACTIONS[name];
    const ok = await confirmAction(
      spec.title,
      `${run.period_start} → ${run.period_end}\nTotals: ${totalsLine(run.totals)}\n\n${spec.explain}`,
      spec.label,
    );
    if (ok) action.mutate(name);
  }

  const busy = action.isPending || reopen.isPending;
  const stale = error instanceof ApiError && error.code === 'payroll_run_stale';

  return (
    <>
      {error ? (
        <Banner tone="danger" testID="payroll-action-error">
          {describePayrollError(error)}
        </Banner>
      ) : null}
      {stale ? (
        <Button
          label="Regenerate"
          testID="stale-regenerate"
          disabled={offline}
          busy={busy}
          onPress={() => void perform('regenerate')}
        />
      ) : null}
      {offline ? (
        <Body muted testID="payroll-offline">
          Payroll actions need an internet connection.
        </Body>
      ) : null}
      {BY_STATUS[run.status].map((name) => (
        <Button
          key={name}
          label={ACTIONS[name].label}
          variant={ACTIONS[name].variant}
          testID={`payroll-${name}`}
          disabled={offline}
          busy={busy}
          onPress={() => void perform(name)}
        />
      ))}
      {run.status === 'approved' ? (
        reopening ? (
          <Card testID="reopen-form">
            <Heading>Reopen to draft</Heading>
            <Body muted>
              The approval is removed; the run can be regenerated and approved again. A reason is
              required and is kept in the history.
            </Body>
            <TextField
              label="Reason"
              testID="reopen-reason"
              value={reason}
              onChangeText={setReason}
              multiline
            />
            <Button
              label="Reopen"
              testID="reopen-confirm"
              disabled={offline || !reason.trim()}
              busy={busy}
              onPress={async () => {
                const ok = await confirmAction(
                  'Reopen this approved run?',
                  `Totals: ${totalsLine(run.totals)}\nReason: ${reason.trim()}`,
                  'Reopen',
                );
                if (ok) reopen.mutate();
              }}
            />
            <Button label="Back" variant="secondary" onPress={() => setReopening(false)} />
          </Card>
        ) : (
          <Button
            label="Reopen"
            variant="secondary"
            testID="payroll-reopen"
            disabled={offline}
            onPress={() => setReopening(true)}
          />
        )
      ) : null}
    </>
  );
}

const EXPORT_LABELS: Record<ExportKind, string> = {
  summary: 'Export summary (CSV)',
  detail: 'Export detail (CSV)',
  timelog: 'Export TIME LOG (CSV)',
};

const CSV_MIME = 'text/csv';
const CSV_UTI = 'public.comma-separated-values-text';
const BOM = '\uFEFF';

/** The server's file name, made safe for the cache directory. */
export function safeCsvName(filename: string | null, kind: ExportKind): string {
  const base = (filename ?? `payroll_${kind}.csv`).replace(/[^A-Za-z0-9._-]/g, '_');
  return base.toLowerCase().endsWith('.csv') ? base : `${base}.csv`;
}

/**
 * Writes the CSV (with its byte-order mark, so Excel reads accents) to the cache as
 * a real .csv file and opens the share sheet with it. When the file cannot be shared
 * (no sharing on this device, or the file could not be written) it shares the text
 * instead, as before.
 */
export async function shareCsv(text: string, filename: string | null, kind: ExportKind) {
  const name = safeCsvName(filename, kind);
  try {
    if (await Sharing.isAvailableAsync()) {
      const file = new File(Paths.cache, name);
      file.create({ overwrite: true });
      await file.write(BOM + text);
      await Sharing.shareAsync(file.uri, {
        mimeType: CSV_MIME,
        UTI: CSV_UTI,
        dialogTitle: name,
      });
      return 'file' as const;
    }
  } catch {
    // Fall through to the text share below.
  }
  await Share.share({ title: name, message: text });
  return 'text' as const;
}

/** Downloads the CSV, writes it to a file and opens the share sheet with it. */
export function ExportButtons({ run }: { run: RunDetail }) {
  const { isOnline } = useNetworkStatus();
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState<ExportKind | null>(null);

  async function share(kind: ExportKind) {
    setError(null);
    setBusy(kind);
    try {
      const { text, filename } = await exportRunCsv(run.id, kind);
      await shareCsv(text, filename, kind);
    } catch (e) {
      setError(e);
    } finally {
      setBusy(null);
    }
  }

  return (
    <>
      {error ? <Banner tone="danger">{describePayrollError(error)}</Banner> : null}
      {(['summary', 'detail', 'timelog'] as const).map((kind) => (
        <Button
          key={kind}
          label={EXPORT_LABELS[kind]}
          variant="secondary"
          testID={`export-${kind}`}
          disabled={isOnline === false}
          busy={busy === kind}
          onPress={() => void share(kind)}
        />
      ))}
      {run.status === 'draft' ? (
        <Body muted>Draft exports are marked DRAFT: the figures are not final.</Body>
      ) : null}
    </>
  );
}
