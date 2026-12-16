import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Stack, useLocalSearchParams } from 'expo-router';
import { useState } from 'react';

import { describeError } from '@/api/error-messages';
import {
  Banner,
  Body,
  Button,
  Card,
  Heading,
  QueryState,
  Screen,
  StatusBadge,
  TextField,
} from '@/components/ui';
import { useAuth } from '@/features/auth/auth-provider';
import { Capability, useCan } from '@/features/auth/capabilities';
import { useNetworkStatus } from '@/hooks/use-network-status';
import { formatDateTime } from '@/lib/company-time';
import { confirmAction } from '@/lib/confirm';

import { decideCorrection } from '../api';
import { correctionKeys, useStaffCorrection } from '../hooks';
import { KIND_LABELS, LUNCH_SHORT, STATUS_LABELS, type StaffCorrectionDetail } from '../schemas';
import { formatAfter, formatTorontoTime } from '../time-input';

/** One correction: original vs requested, the reason, how late, and the decision. */
export function StaffCorrectionScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const query = useStaffCorrection(Number(id));
  const correction = query.data;
  return (
    <Screen refreshing={query.isRefetching} onRefresh={() => void query.refetch()}>
      <Stack.Screen options={{ title: 'Correction' }} />
      <QueryState
        isLoading={query.isPending}
        error={query.error ? describeError(query.error) : null}
      />
      {correction ? <Detail correction={correction} /> : null}
    </Screen>
  );
}

function Detail({ correction }: { correction: StaffCorrectionDetail }) {
  const { user } = useAuth();
  const can = useCan();
  const queryClient = useQueryClient();
  const { isOnline } = useNetworkStatus();
  const offline = isOnline === false;
  const [note, setNote] = useState('');
  const [noteError, setNoteError] = useState<string | null>(null);
  const after = formatAfter(correction.requested_after_seconds);
  const own = user?.employee?.id === correction.session.employee.id;
  const canDecide = can(Capability.attendanceReview) && correction.status === 'pending';

  const decide = useMutation({
    mutationFn: (decision: 'approve' | 'reject') =>
      decideCorrection(correction.id, decision, note.trim()),
    onSuccess: async () => {
      setNote('');
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: correctionKeys.all }),
        queryClient.invalidateQueries({ queryKey: ['timekeeping'] }),
        queryClient.invalidateQueries({ queryKey: ['payroll'] }),
      ]);
    },
  });

  async function act(decision: 'approve' | 'reject') {
    if (decision === 'reject' && !note.trim()) {
      setNoteError('Say why the correction is rejected.');
      return;
    }
    setNoteError(null);
    const ok = await confirmAction(
      decision === 'approve' ? 'Approve this correction?' : 'Reject this correction?',
      decision === 'approve'
        ? "The corrected time takes effect and the employee's day is no longer held back."
        : 'The times stay as recorded.',
      decision === 'approve' ? 'Approve' : 'Reject',
    );
    if (ok) decide.mutate(decision);
  }

  return (
    <>
      <Card testID="correction-header">
        <Heading>
          {correction.session.employee.name} · {correction.session.job.job_number}
        </Heading>
        <StatusBadge label={STATUS_LABELS[correction.status]} tone="info" />
        <Body muted>Work date {correction.session.work_date} · times in Toronto time</Body>
      </Card>

      <Card testID="correction-times">
        <Heading>{KIND_LABELS[correction.kind]}</Heading>
        {correction.kind === 'client_manager' ? (
          <>
            <Body testID="correction-original-manager">
              Current Client Manager: {correction.original_client_manager?.name ?? 'not chosen'}
            </Body>
            <Body testID="correction-requested-manager">
              Requested Client Manager: {correction.requested_client_manager?.name ?? '?'}
            </Body>
          </>
        ) : correction.kind === 'lunch' ? (
          <>
            <Body testID="correction-original-lunch">
              Current lunch:{' '}
              {correction.original_lunch ? LUNCH_SHORT[correction.original_lunch] : 'none recorded'}
            </Body>
            <Body testID="correction-requested-lunch">
              Requested lunch:{' '}
              {correction.requested_lunch ? LUNCH_SHORT[correction.requested_lunch] : '?'}
            </Body>
          </>
        ) : (
          <>
            <Body testID="correction-original-time">
              {correction.original_time
                ? `Recorded: ${formatTorontoTime(correction.original_time)}`
                : 'Recorded: no clock-out (the session is open)'}
            </Body>
            <Body testID="correction-requested-time">
              Requested:{' '}
              {correction.requested_time ? formatTorontoTime(correction.requested_time) : '?'}
            </Body>
          </>
        )}
        {correction.travel_minutes !== null && correction.travel_minutes !== undefined ? (
          <Body>Travel: {correction.travel_minutes} min</Body>
        ) : null}
        {after ? (
          <Body muted testID="correction-after">
            {correction.kind === 'lunch'
              ? `Requested ${after.toLowerCase()} the end of the day`
              : correction.kind === 'client_manager'
                ? `Requested ${after.toLowerCase()} the clock-in`
                : `Requested ${after.toLowerCase()} the time being corrected`}
          </Body>
        ) : null}
        <Body>Reason: {correction.reason}</Body>
        <Body muted>
          Asked by {correction.requested_by?.name ?? 'unknown'} ·{' '}
          {formatDateTime(correction.created_at)}
        </Body>
      </Card>

      {correction.late_refused_clock_outs.length ? (
        <Card testID="late-refused">
          <Heading>Clock-outs that arrived later</Heading>
          <Body muted>
            The employee&apos;s phone sent clock-outs after this request, and they were refused. One
            of them may hold the real time.
          </Body>
          {correction.late_refused_clock_outs.map((item) => (
            <Body key={`${item.captured_at}-${item.received_at}`}>
              Captured {formatTorontoTime(item.captured_at)}, received{' '}
              {formatTorontoTime(item.received_at)} · refused: {item.code.replace(/_/g, ' ')}
            </Body>
          ))}
        </Card>
      ) : null}

      {correction.status !== 'pending' ? (
        <Card testID="correction-decision">
          <Heading>{STATUS_LABELS[correction.status]}</Heading>
          {correction.decided_by ? (
            <Body muted>
              By {correction.decided_by.name}
              {correction.decided_at ? ` · ${formatDateTime(correction.decided_at)}` : ''}
            </Body>
          ) : null}
          {correction.decision_note ? <Body>{correction.decision_note}</Body> : null}
        </Card>
      ) : null}

      {decide.error ? (
        <Banner tone="danger" testID="decision-error">
          {describeError(decide.error)}
        </Banner>
      ) : null}
      {offline ? (
        <Banner tone="warning" testID="corrections-offline">
          Corrections need an internet connection.
        </Banner>
      ) : null}
      {canDecide && own ? (
        <Body muted testID="own-correction">
          You cannot decide a correction to your own attendance. Another Manager or Admin will.
        </Body>
      ) : null}
      {canDecide && !own ? (
        <Card testID="decision-form">
          <Heading>Decision</Heading>
          <TextField
            label="Note (required to reject)"
            testID="decision-note"
            value={note}
            onChangeText={(text) => {
              setNote(text);
              setNoteError(null);
            }}
            multiline
            error={noteError ?? undefined}
          />
          <Button
            label="Approve"
            testID="correction-approve"
            disabled={offline}
            busy={decide.isPending}
            onPress={() => void act('approve')}
          />
          <Button
            label="Reject"
            variant="danger"
            testID="correction-reject"
            disabled={offline}
            busy={decide.isPending}
            onPress={() => void act('reject')}
          />
        </Card>
      ) : null}
    </>
  );
}
