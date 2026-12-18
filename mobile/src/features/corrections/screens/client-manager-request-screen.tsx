import { Stack, useLocalSearchParams } from 'expo-router';

import { describeError } from '@/api/error-messages';
import { Banner, QueryState, Screen } from '@/components/ui';
import { clientManagersToAsk } from '@/features/jobs/client-managers';
import { useJob } from '@/features/jobs/hooks';
import { useMySession } from '@/features/timekeeping/hooks';

import { ClientManagerForm } from '../components/client-manager-form';

/** An employee asks to change the Client Manager of one of their own sessions (online only). */
export function RequestClientManagerScreen() {
  const { sessionId } = useLocalSearchParams<{ sessionId: string }>();
  const query = useMySession(Number(sessionId));
  const session = query.data?.data;
  const job = useJob(session?.job.id ?? Number.NaN);
  const managers = clientManagersToAsk(job.data?.data);
  return (
    <Screen>
      <Stack.Screen options={{ title: 'Change Client Manager' }} />
      <QueryState
        isLoading={query.isPending}
        error={query.error ? describeError(query.error) : null}
      />
      {session && !job.isPending && managers.length === 0 && !session.client_manager ? (
        <Banner tone="info" testID="cm-not-applicable">
          This job&apos;s client has no active Client Managers.
        </Banner>
      ) : null}
      {session ? (
        <ClientManagerForm
          mode="request"
          target={{
            sessionId: session.id,
            label: `${session.job.job_number} · ${session.job.name}`,
            current: session.client_manager ?? null,
            managers,
            batchSessions: session.clock_in_batch_sessions ?? null,
          }}
        />
      ) : null}
    </Screen>
  );
}
