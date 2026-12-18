import { Stack, useLocalSearchParams } from 'expo-router';

import { describeError } from '@/api/error-messages';
import { Banner, QueryState, Screen } from '@/components/ui';
import { useStaffSession } from '@/features/attendance/hooks';
import { useAuth } from '@/features/auth/auth-provider';
import { Capability, useCan } from '@/features/auth/capabilities';

import { LunchForm } from '../components/lunch-form';

/** Managers and Admins change the lunch of someone else's day now (never their own). */
export function DirectLunchScreen() {
  const { sessionId } = useLocalSearchParams<{ sessionId: string }>();
  const { user } = useAuth();
  const can = useCan();
  const query = useStaffSession(Number(sessionId));
  const session = query.data;

  if (!can(Capability.attendanceReview)) {
    return (
      <Screen>
        <Banner tone="danger">
          Only Managers and Admins can change someone else&apos;s lunch.
        </Banner>
      </Screen>
    );
  }
  const own = session !== undefined && user?.employee?.id === session.employee.id;
  return (
    <Screen>
      <Stack.Screen options={{ title: 'Change lunch' }} />
      <QueryState
        isLoading={query.isPending}
        error={query.error ? describeError(query.error) : null}
      />
      {session && own ? (
        <Banner tone="info" testID="own-session">
          You cannot change your own attendance directly. Ask another Manager or Admin, or send a
          request from History.
        </Banner>
      ) : null}
      {session && !own ? (
        <LunchForm
          mode="direct"
          target={{
            sessionId: session.id,
            workDate: session.work_date,
            label: `${session.employee.name} · ${session.job.job_number}`,
            effective: session.workday?.lunch ?? null,
            recorded: session.workday?.recorded_lunch ?? null,
          }}
        />
      ) : null}
    </Screen>
  );
}
