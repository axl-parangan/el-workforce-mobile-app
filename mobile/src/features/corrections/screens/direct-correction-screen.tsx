import { Stack, useLocalSearchParams } from 'expo-router';

import { describeError } from '@/api/error-messages';
import { Banner, QueryState, Screen } from '@/components/ui';
import { useAuth } from '@/features/auth/auth-provider';
import { Capability, useCan } from '@/features/auth/capabilities';
import { useStaffSession } from '@/features/attendance/hooks';
import { effectiveClockIn, effectiveClockOut } from '@/features/timekeeping/schemas';

import { CorrectionForm } from '../components/correction-form';

/** Managers and Admins correct someone else's session now (never their own). */
export function DirectCorrectionScreen() {
  const { sessionId } = useLocalSearchParams<{ sessionId: string }>();
  const { user } = useAuth();
  const can = useCan();
  const query = useStaffSession(Number(sessionId));
  const session = query.data;

  if (!can(Capability.attendanceReview)) {
    return (
      <Screen>
        <Banner tone="danger">
          Only Managers and Admins can correct someone else&apos;s time.
        </Banner>
      </Screen>
    );
  }
  return (
    <Screen>
      <Stack.Screen options={{ title: 'Correct this session' }} />
      <QueryState
        isLoading={query.isPending}
        error={query.error ? describeError(query.error) : null}
      />
      {session && user?.employee?.id === session.employee.id ? (
        <Banner tone="info" testID="own-session">
          You cannot correct your own attendance directly. Ask another Manager or Admin, or send a
          request from History.
        </Banner>
      ) : null}
      {session && user?.employee?.id !== session.employee.id ? (
        <CorrectionForm
          mode="direct"
          target={{
            id: session.id,
            label: `${session.employee.name} · ${session.job.job_number}`,
            workDate: session.work_date,
            status: session.session_status,
            clockIn: effectiveClockIn(session),
            clockOut: effectiveClockOut(session),
            travelMinutes: session.travel_minutes ?? null,
          }}
        />
      ) : null}
    </Screen>
  );
}
