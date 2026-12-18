import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { StyleSheet, View } from 'react-native';

import { Banner, Body, Button, StatusBadge, TextField } from '@/components/ui';
import { Capability, useCan } from '@/features/auth/capabilities';
import { useNetworkStatus } from '@/hooks/use-network-status';
import { confirmAction } from '@/lib/confirm';

import { revokeSignOff, signOffGroup } from '../api';
import { describePayrollError, hoursFromSeconds } from '../format';
import { payrollKeys } from '../hooks';
import {
  SIGNOFF_REASON_LABELS,
  SIGNOFF_STATE_LABELS,
  type JobGroup,
  type SignOffState,
} from '../schemas';

const TONES: Record<SignOffState, 'success' | 'warning' | 'neutral'> = {
  current: 'success',
  stale: 'warning',
  missing: 'neutral',
};

export function sessionCount(job: JobGroup): number {
  return job.employees.reduce(
    (total, employee) => total + employee.days.reduce((days, day) => days + day.sessions.length, 0),
    0,
  );
}

/**
 * The sign-off badge of a job group, plus (Admins only) "Sign off" and "Revoke". Managers see the
 * badge only. Online only; hours and session count only, never money (ADR 014).
 */
export function SignOffControls({
  job,
  periodStart,
  locked,
}: {
  job: JobGroup;
  periodStart: string;
  /** The period's run is approved or paid: re-signing and revoking are refused until a reopen. */
  locked: boolean;
}) {
  const state = job.signoff_state;
  const can = useCan();
  const { isOnline } = useNetworkStatus();
  const queryClient = useQueryClient();
  const offline = isOnline === false;
  const [error, setError] = useState<unknown>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [revoking, setRevoking] = useState(false);
  const [reason, setReason] = useState('');
  const managerId = job.client_manager?.id ?? null;

  const refresh = () => queryClient.invalidateQueries({ queryKey: payrollKeys.all });
  const sign = useMutation({
    mutationFn: () => signOffGroup({ jobId: job.job_id, clientManagerId: managerId, periodStart }),
    onMutate: () => {
      setError(null);
      setNotice(null);
    },
    onSuccess: async (signoff) => {
      if (signoff.includes_own_sessions) setNotice('This sign-off includes your own sessions.');
      await refresh();
    },
    onError: setError,
  });
  const revoke = useMutation({
    mutationFn: () => revokeSignOff(job.signoff_id!, reason.trim()),
    onMutate: () => setError(null),
    onSuccess: async () => {
      setRevoking(false);
      setReason('');
      await refresh();
    },
    onError: setError,
  });

  if (!state) return null;
  const isAdmin = can(Capability.payrollSignOffJobs);
  const count = sessionCount(job);
  const hours = `${hoursFromSeconds(job.payable_seconds)} payable · ${count} ${count === 1 ? 'session' : 'sessions'}`;
  const busy = sign.isPending || revoke.isPending;

  async function confirmSign() {
    const who = job.client_manager?.name ?? 'No Client Manager';
    const ok = await confirmAction(
      state === 'stale' ? 'Sign off again?' : 'Sign off this job group?',
      `${job.job_number} · ${who}\n${periodStart}\n` +
        `Worked ${hoursFromSeconds(job.elapsed_seconds)} · lunch ${hoursFromSeconds(job.lunch_deduction_seconds)} · travel ${hoursFromSeconds(job.travel_seconds)}\n` +
        `${hours}` +
        (job.signoff_warning ? '\n\nNo Client Manager was chosen for this time.' : ''),
      'Sign off',
    );
    if (ok) sign.mutate();
  }

  return (
    <View style={styles.box} testID={`signoff-${job.job_id}-${managerId ?? 'none'}`}>
      <StatusBadge
        label={SIGNOFF_STATE_LABELS[state]}
        tone={TONES[state]}
        testID={`signoff-badge-${job.job_id}-${managerId ?? 'none'}`}
      />
      {job.signoff_warning ? (
        <StatusBadge label="No Client Manager" tone="warning" testID="signoff-no-manager" />
      ) : null}
      {error ? (
        <Banner tone="danger" testID="signoff-error">
          {describePayrollError(error)}
        </Banner>
      ) : null}
      {notice ? (
        <Body muted testID="signoff-own">
          {notice}
        </Body>
      ) : null}
      {isAdmin ? (
        <>
          {state !== 'current' ? (
            <Button
              label={state === 'stale' ? 'Sign off again' : 'Sign off'}
              testID={`signoff-sign-${job.job_id}-${managerId ?? 'none'}`}
              disabled={offline || (state === 'stale' && locked)}
              busy={sign.isPending}
              onPress={() => void confirmSign()}
            />
          ) : null}
          {job.signoff_id && !revoking ? (
            <Button
              label="Revoke"
              variant="secondary"
              testID={`signoff-revoke-${job.job_id}-${managerId ?? 'none'}`}
              disabled={offline || locked}
              onPress={() => setRevoking(true)}
            />
          ) : null}
          {locked && state !== 'missing' ? (
            <Body muted testID="signoff-locked">
              The run is approved or paid. Reopen it to change this sign-off.
            </Body>
          ) : null}
          {revoking ? (
            <View testID="revoke-form" style={styles.box}>
              <TextField
                label="Why is it revoked?"
                testID="revoke-reason"
                value={reason}
                onChangeText={setReason}
                multiline
              />
              <Button
                label="Revoke sign-off"
                variant="danger"
                testID="revoke-confirm"
                disabled={offline || !reason.trim()}
                busy={busy}
                onPress={async () => {
                  const ok = await confirmAction(
                    'Revoke this sign-off?',
                    `${job.job_number} · ${job.client_manager?.name ?? 'No Client Manager'}\nReason: ${reason.trim()}`,
                    'Revoke',
                  );
                  if (ok) revoke.mutate();
                }}
              />
              <Button label="Back" variant="secondary" onPress={() => setRevoking(false)} />
            </View>
          ) : null}
        </>
      ) : null}
      {state === 'stale' ? (
        <Body muted testID="signoff-stale-note">
          The hours of this group changed after it was signed off.
        </Body>
      ) : null}
    </View>
  );
}

/** "a session was added; hours changed" from a stale group's reasons. */
export function reasonsLine(reasons: string[]): string {
  return reasons.map((r) => SIGNOFF_REASON_LABELS[r] ?? r).join('; ');
}

const styles = StyleSheet.create({ box: { gap: 8, paddingHorizontal: 16, paddingBottom: 12 } });
