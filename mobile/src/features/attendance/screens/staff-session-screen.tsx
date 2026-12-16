import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useLocalSearchParams, useRouter } from 'expo-router';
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
  TextField,
} from '@/components/ui';
import { useAuth } from '@/features/auth/auth-provider';
import { Capability, can, useRolePath } from '@/features/auth/capabilities';
import { reviewSession } from '@/features/timekeeping/api';
import { SessionDetails } from '@/features/timekeeping/components/session-details';
import type { StaffSession } from '@/features/timekeeping/schemas';
import { useNetworkStatus } from '@/hooks/use-network-status';
import { formatDateTime } from '@/lib/company-time';

import { useStaffSession } from '../hooks';
import { TERMS } from '@/i18n/labels';

/** Why the review form is not offered, or null when it is. Mirrors the server rules. */
export function reviewBlocker(
  user: Parameters<typeof can>[0],
  session: StaffSession,
): string | null {
  if (!can(user, Capability.attendanceReview)) return 'Managers and Admins review attendance.';
  if (user?.employee?.id === session.employee.id) {
    return 'You cannot review your own timesheet. Another Manager or Admin will review it.';
  }
  if (session.session_status === 'open') return 'Open sessions can be reviewed once they close.';
  if (isPayrollLocked(session)) {
    return `This session is in a ${session.payroll_status} payroll run, so its review can no longer change.`;
  }
  return null;
}

/** The server refuses reviews of sessions in approved or paid payroll runs. */
export function isPayrollLocked(session: StaffSession): boolean {
  return session.payroll_status === 'approved' || session.payroll_status === 'paid';
}

export function StaffSessionScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const { user } = useAuth();
  const query = useStaffSession(Number(id));
  const session = query.data;
  const router = useRouter();
  const to = useRolePath();
  const { isOnline } = useNetworkStatus();
  // The server refuses a direct correction to your own session anyway (ADR 013).
  const canCorrect =
    can(user, Capability.attendanceReview) &&
    session !== undefined &&
    user?.employee?.id !== session.employee.id;

  return (
    <Screen refreshing={query.isRefetching} onRefresh={() => void query.refetch()}>
      <QueryState
        isLoading={query.isPending}
        error={query.error ? describeError(query.error) : null}
      />
      {session ? (
        <>
          <SessionDetails session={session} />
          {canCorrect ? (
            <Button
              label="Correct this session"
              variant="secondary"
              testID="direct-correction"
              disabled={isOnline === false || isPayrollLocked(session)}
              onPress={() => router.push(to(`/attendance/correct?sessionId=${session.id}`))}
            />
          ) : null}
          {canCorrect ? (
            <Button
              label="Change lunch for this day"
              variant="secondary"
              testID="direct-lunch"
              disabled={isOnline === false || isPayrollLocked(session)}
              onPress={() => router.push(to(`/attendance/lunch?sessionId=${session.id}`))}
            />
          ) : null}
          {canCorrect ? (
            // Pay-neutral: allowed on paid sessions too.
            <Button
              label="Change Client Manager"
              variant="secondary"
              testID="direct-client-manager"
              disabled={isOnline === false}
              onPress={() => router.push(to(`/attendance/client-manager?sessionId=${session.id}`))}
            />
          ) : null}
          {canCorrect && isPayrollLocked(session) ? (
            <Body muted testID="correction-locked">
              This session is in a {session.payroll_status} payroll run, so its times cannot be
              corrected.
            </Body>
          ) : null}
          <Card>
            <Heading>Reviews</Heading>
            {session.reviews.length === 0 ? <Body muted>Not reviewed yet.</Body> : null}
            {session.reviews.map((review) => (
              <Body key={review.id}>
                {review.decision === 'approved' ? 'Approved' : 'Rejected'} by{' '}
                {review.reviewed_by?.email ?? 'unknown'} on {formatDateTime(review.reviewed_at)}:{' '}
                {review.reason}
              </Body>
            ))}
          </Card>
          {isPayrollLocked(session) && can(user, Capability.attendanceReview) ? (
            <ReviewForm session={session} disabledReason={reviewBlocker(user, session)} />
          ) : reviewBlocker(user, session) ? (
            <Body muted>{reviewBlocker(user, session)}</Body>
          ) : (
            <ReviewForm session={session} />
          )}
        </>
      ) : null}
    </Screen>
  );
}

/** With ``disabledReason`` the buttons are disabled and the reason is shown. */
function ReviewForm({
  session,
  disabledReason = null,
}: {
  session: StaffSession;
  disabledReason?: string | null;
}) {
  const queryClient = useQueryClient();
  const [reason, setReason] = useState('');
  const [error, setError] = useState<string | null>(null);
  const mutation = useMutation({
    mutationFn: (decision: 'approved' | 'rejected') =>
      reviewSession(session.id, decision, reason.trim()),
    onSuccess: async () => {
      setReason('');
      await queryClient.invalidateQueries({ queryKey: ['timekeeping', 'staff'] });
    },
    onError: (e) => setError(describeError(e)),
  });

  function decide(decision: 'approved' | 'rejected') {
    if (!reason.trim()) {
      setError('Enter a reason for the decision.');
      return;
    }
    setError(null);
    mutation.mutate(decision);
  }

  return (
    <Card>
      <Heading>Review</Heading>
      {error ? <Banner tone="danger">{error}</Banner> : null}
      {disabledReason ? (
        <Banner tone="info" testID="review-locked">
          {disabledReason}
        </Banner>
      ) : null}
      <TextField
        label="Reason"
        value={reason}
        onChangeText={setReason}
        placeholder={`Required, e.g. Confirmed with the ${TERMS.crewLeader}`}
        multiline
        editable={!disabledReason}
      />
      <Button
        label="Approve"
        testID="approve"
        busy={mutation.isPending}
        disabled={Boolean(disabledReason)}
        onPress={() => decide('approved')}
      />
      <Button
        label="Reject"
        variant="danger"
        testID="reject"
        busy={mutation.isPending}
        disabled={Boolean(disabledReason)}
        onPress={() => decide('rejected')}
      />
      <Body muted>Decisions are kept as history. Punches and location data are never changed.</Body>
    </Card>
  );
}
