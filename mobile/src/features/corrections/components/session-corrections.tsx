import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import { describeError } from '@/api/error-messages';
import { Banner, Body, Button, Card, Heading, StatusBadge } from '@/components/ui';
import { useAuth } from '@/features/auth/auth-provider';
import { useNetworkStatus } from '@/hooks/use-network-status';
import { confirmAction } from '@/lib/confirm';

import { withdrawCorrection } from '../api';
import { correctionKeys } from '../hooks';
import { KIND_LABELS, STATUS_LABELS, type Correction } from '../schemas';
import { formatTorontoTime } from '../time-input';

const TONES = {
  pending: 'warning',
  approved: 'success',
  rejected: 'danger',
  withdrawn: 'neutral',
} as const;

/**
 * The correction requests of one session, newest first, with their status and the
 * decider's note. The requester can withdraw a pending one (after a confirmation);
 * online only.
 */
export function SessionCorrections({
  corrections,
  allowWithdraw = false,
}: {
  corrections: Correction[];
  allowWithdraw?: boolean;
}) {
  if (corrections.length === 0) return null;
  return <CorrectionList corrections={corrections} allowWithdraw={allowWithdraw} />;
}

function CorrectionList({
  corrections,
  allowWithdraw,
}: {
  corrections: Correction[];
  allowWithdraw: boolean;
}) {
  const { user } = useAuth();
  const queryClient = useQueryClient();
  const { isOnline } = useNetworkStatus();
  const [error, setError] = useState<unknown>(null);
  const withdraw = useMutation({
    mutationFn: (id: number) => withdrawCorrection(id),
    onMutate: () => setError(null),
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['timekeeping'] }),
        queryClient.invalidateQueries({ queryKey: correctionKeys.all }),
      ]);
    },
    onError: setError,
  });

  async function confirmWithdraw(id: number) {
    const ok = await confirmAction(
      'Withdraw this request?',
      'Your request is cancelled. You can send a new one.',
      'Withdraw',
    );
    if (ok) withdraw.mutate(id);
  }

  return (
    <Card testID="session-corrections">
      <Heading>Corrections</Heading>
      {error ? (
        <Banner tone="danger" testID="withdraw-error">
          {describeError(error)}
        </Banner>
      ) : null}
      {corrections.map((c) => (
        <Card key={c.id} testID={`correction-${c.id}`}>
          <StatusBadge label={STATUS_LABELS[c.status]} tone={TONES[c.status]} />
          <Body>
            {KIND_LABELS[c.kind]}:{' '}
            {c.original_time ? `${formatTorontoTime(c.original_time)} → ` : ''}
            {formatTorontoTime(c.requested_time)}
          </Body>
          <Body muted>Reason: {c.reason}</Body>
          {c.travel_minutes !== null && c.travel_minutes !== undefined ? (
            <Body muted>Travel: {c.travel_minutes} min</Body>
          ) : null}
          {c.status !== 'pending' && c.decision_note ? (
            <Body testID={`correction-${c.id}-note`}>
              {c.decided_by?.name ?? 'A Manager'}: {c.decision_note}
            </Body>
          ) : null}
          {allowWithdraw && c.status === 'pending' && c.requested_by?.id === user?.id ? (
            <Button
              compact
              variant="secondary"
              label="Withdraw request"
              testID={`withdraw-${c.id}`}
              disabled={isOnline === false}
              busy={withdraw.isPending}
              onPress={() => void confirmWithdraw(c.id)}
            />
          ) : null}
        </Card>
      ))}
    </Card>
  );
}
