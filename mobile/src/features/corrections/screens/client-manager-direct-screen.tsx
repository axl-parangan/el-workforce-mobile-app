import { Stack, useLocalSearchParams } from 'expo-router';

import { describeError } from '@/api/error-messages';
import { Banner, QueryState, Screen } from '@/components/ui';
import { useStaffSession } from '@/features/attendance/hooks';
import { useAuth } from '@/features/auth/auth-provider';
import { Capability, useCan } from '@/features/auth/capabilities';
import { clientManagersToAsk } from '@/features/jobs/client-managers';
import { useJob } from '@/features/jobs/hooks';

import { ClientManagerForm } from '../components/client-manager-form';

/** Managers and Admins change the Client Manager of someone else's session now, never their own. */
export function DirectClientManagerScreen() {
  const { sessionId } = useLocalSearchParams<{ sessionId: string }>();
  const { user } = useAuth();
  const can = useCan();
  const query = useStaffSession(Number(sessionId));
  const session = query.data;
  const job = useJob(session?.job.id ?? Number.NaN);

  if (!can(Capability.attendanceReview)) {
    return (
      <Screen>
        <Banner tone="danger">
          Only Managers and Admins can change someone else&apos;s Client Manager.
        </Banner>
      </Screen>
    );
  }
  const own = session !== undefined && user?.employee?.id === session.employee.id;
  return (
    <Screen>
      <Stack.Screen options={{ title: 'Change Client Manager' }} />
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
        <ClientManagerForm
          mode="direct"
          target={{
            sessionId: session.id,
            label: `${session.employee.name} · ${session.job.job_number}`,
            current: session.client_manager ?? null,
            managers: clientManagersToAsk(job.data?.data),
            batchSessions: session.clock_in_batch_sessions ?? null,
          }}
        />
      ) : null}
    </Screen>
  );
}
