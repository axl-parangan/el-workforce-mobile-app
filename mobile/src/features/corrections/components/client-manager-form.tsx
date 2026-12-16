import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useRouter } from 'expo-router';
import { useState } from 'react';

import { describeError } from '@/api/error-messages';
import { Banner, Body, Button, Card, Heading, TextField } from '@/components/ui';
import type { ClientManagerOption } from '@/features/jobs/schemas';
import { useNetworkStatus } from '@/hooks/use-network-status';
import { confirmAction } from '@/lib/confirm';

import { directCorrection, directCorrectionForBatch, requestCorrection } from '../api';
import { correctionKeys } from '../hooks';
import type { BatchCorrectionResult } from '../schemas';
import { reasonHint, reasonProblem } from '../time-input';

export type ClientManagerTarget = {
  sessionId: number;
  label: string;
  /** The effective Client Manager now, or null (not chosen). */
  current: ClientManagerOption | null;
  /** The job's active Client Managers (no clearing: a correction picks one of them). */
  managers: ClientManagerOption[];
  /** How many sessions this session's clock-in created (more than 1: a group clock-in). */
  batchSessions: number | null;
};

const SKIPPED_REASON = 'already on this Client Manager';

/**
 * Change which Client Manager a session's time is for (ADR 012, Phase 4 revised). Pay-neutral:
 * it is allowed on paid sessions. Online only. An employee's request, or a Manager's or
 * Admin's direct correction, optionally for everyone in the same clock-in.
 */
export function ClientManagerForm({
  target,
  mode,
}: {
  target: ClientManagerTarget;
  mode: 'request' | 'direct';
}) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const { isOnline } = useNetworkStatus();
  const offline = isOnline === false;
  const [choice, setChoice] = useState<number | null>(null);
  const [reason, setReason] = useState('');
  const [touched, setTouched] = useState(false);
  const [wholeCrew, setWholeCrew] = useState(false);
  const [done, setDone] = useState<BatchCorrectionResult | null>(null);

  const groupSize = target.batchSessions ?? 1;
  const canBatch = mode === 'direct' && groupSize > 1;
  const chosen = target.managers.find((m) => m.id === choice) ?? null;
  const problem = reasonProblem(reason);
  const unchanged = choice !== null && choice === target.current?.id && !wholeCrew;

  const submit = useMutation({
    mutationFn: async () => {
      if (choice === null) throw new Error('Choose a Client Manager.');
      const input = {
        kind: 'client_manager' as const,
        requested_client_manager_id: choice,
        reason: reason.trim(),
      };
      if (mode === 'request') return requestCorrection(target.sessionId, input);
      if (wholeCrew) return directCorrectionForBatch(target.sessionId, input);
      return directCorrection(target.sessionId, input);
    },
    onSuccess: async (result) => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['timekeeping'] }),
        queryClient.invalidateQueries({ queryKey: correctionKeys.all }),
        queryClient.invalidateQueries({ queryKey: ['payroll'] }),
      ]);
      if ('results' in result) setDone(result);
      else router.back();
    },
  });

  async function send() {
    setTouched(true);
    if (choice === null || unchanged || problem) return;
    if (mode === 'direct') {
      const ok = await confirmAction(
        wholeCrew ? 'Change everyone in this clock-in?' : 'Change this Client Manager now?',
        wholeCrew
          ? `Client Manager for all ${groupSize} sessions of this clock-in: ${chosen?.name}.\nSessions already on ${chosen?.name} are skipped. Nothing changes if any session cannot be corrected.\nIt takes effect immediately and is recorded under your name.`
          : `Client Manager for ${target.label}: ${chosen?.name}.\nIt takes effect immediately and is recorded under your name.`,
        'Apply',
      );
      if (!ok) return;
    }
    submit.mutate();
  }

  if (done) {
    return (
      <Card testID="batch-result">
        <Heading>Done</Heading>
        <Body testID="batch-changed">
          Changed {done.count} {done.count === 1 ? 'session' : 'sessions'} to {chosen?.name}.
        </Body>
        {done.skipped.length ? (
          <>
            <Body testID="batch-skipped">
              Skipped {done.skipped.length} ({SKIPPED_REASON}):
            </Body>
            {done.skipped.map((s) => (
              <Body key={s.session_id} muted>
                {s.employee.name}
              </Body>
            ))}
          </>
        ) : null}
        <Button label="Done" testID="batch-done" onPress={() => router.back()} />
      </Card>
    );
  }

  return (
    <>
      <Card testID="cm-session">
        <Heading>{target.label}</Heading>
        <Body muted>Which Client Manager the time is for. It never changes pay.</Body>
      </Card>
      {offline ? (
        <Banner tone="warning" testID="corrections-offline">
          Corrections need an internet connection.
        </Banner>
      ) : null}
      {submit.error ? (
        <Banner tone="danger" testID="cm-error">
          {describeError(submit.error)}
        </Banner>
      ) : null}

      <Card>
        <Heading>Client Manager</Heading>
        <Body testID="cm-current">Currently: {target.current?.name ?? 'Not chosen'}</Body>
        {target.managers.length === 0 ? (
          <Body muted testID="cm-none">
            No active Client Managers are available for this job.
          </Body>
        ) : (
          target.managers.map((manager) => (
            <Button
              key={manager.id}
              variant={choice === manager.id ? 'primary' : 'secondary'}
              label={manager.name}
              testID={`cm-pick-${manager.id}`}
              onPress={() => setChoice(manager.id)}
            />
          ))
        )}
        {chosen ? (
          <Body muted testID="cm-selected">
            Selected: {chosen.name}
          </Body>
        ) : null}
        {touched && choice === null ? (
          <Banner tone="danger" testID="cm-choice-error">
            Choose a Client Manager.
          </Banner>
        ) : null}
        {touched && unchanged ? (
          <Banner tone="danger" testID="cm-unchanged">
            That is already the Client Manager for this session. Choose another.
          </Banner>
        ) : null}
      </Card>

      {canBatch ? (
        <Card>
          <Button
            variant={wholeCrew ? 'primary' : 'secondary'}
            label={`Apply to everyone in this clock-in (${groupSize})`}
            testID="cm-batch"
            onPress={() => setWholeCrew((on) => !on)}
          />
          {wholeCrew ? (
            <Body muted testID="cm-batch-note">
              This clock-in created {groupSize} sessions. All of them change to{' '}
              {chosen?.name ?? 'the Client Manager you choose'}; sessions already on it are skipped,
              and nothing changes if any session cannot be corrected.
            </Body>
          ) : null}
        </Card>
      ) : null}

      <Card>
        <Heading>Reason</Heading>
        <TextField
          label="Why does it need changing?"
          testID="cm-reason"
          value={reason}
          onChangeText={setReason}
          multiline
          placeholder="For example: this time was for the other manager"
        />
        <Body muted={!problem} testID="reason-hint">
          {reasonHint(reason)}
        </Body>
        {touched && problem ? <Banner tone="danger">{problem}</Banner> : null}
      </Card>

      <Button
        label={mode === 'direct' ? 'Apply Client Manager change' : 'Send request'}
        testID="cm-submit"
        busy={submit.isPending}
        disabled={offline || target.managers.length === 0}
        onPress={() => void send()}
      />
      <Body muted>
        {mode === 'direct'
          ? 'The change takes effect at once. Pay is not affected.'
          : 'A Manager or Admin decides your request. Your pay is not affected.'}
      </Body>
    </>
  );
}
