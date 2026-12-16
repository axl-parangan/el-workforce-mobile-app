import { useLocalSearchParams, useRouter } from 'expo-router';

import { describeError } from '@/api/error-messages';
import { CacheStatus } from '@/components/cache-status';
import { Body, Button, QueryState, Screen } from '@/components/ui';
import { useRolePath } from '@/features/auth/capabilities';
import { clientManagersToAsk } from '@/features/jobs/client-managers';
import { useJob } from '@/features/jobs/hooks';
import { useNetworkStatus } from '@/hooks/use-network-status';

import { SessionDetails } from '../components/session-details';
import { useMySession } from '../hooks';

export function SessionDetailScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const router = useRouter();
  const to = useRolePath();
  const { isOnline } = useNetworkStatus();
  const query = useMySession(Number(id));
  const session = query.data?.data;
  // The job's active Client Managers, from the cached job: the correction picks one of them.
  const job = useJob(session?.job.id ?? Number.NaN);
  const managers = clientManagersToAsk(job.data?.data);
  const offline = isOnline === false;
  return (
    <Screen refreshing={query.isRefetching} onRefresh={() => void query.refetch()}>
      <CacheStatus cached={query.data} />
      <QueryState
        isLoading={query.isPending}
        error={query.error ? describeError(query.error) : null}
      />
      {session ? (
        <>
          <SessionDetails session={session} allowWithdraw />
          {session.has_pending_correction ? (
            <Body muted testID="correction-pending-note">
              A correction request for this session is waiting for a decision.
            </Body>
          ) : (
            <Button
              label="Request correction"
              variant="secondary"
              testID="request-correction"
              disabled={offline}
              onPress={() => router.push(to(`/history/correct?sessionId=${session.id}`))}
            />
          )}
          {session.lunch_correction_pending ? null : (
            <Button
              label="Change lunch"
              variant="secondary"
              testID="change-lunch"
              disabled={offline}
              onPress={() => router.push(to(`/history/lunch?sessionId=${session.id}`))}
            />
          )}
          {session.session_status === 'closed' && managers.length > 0 ? (
            session.client_manager_correction_pending ? null : (
              <Button
                label="Change Client Manager"
                variant="secondary"
                testID="change-client-manager"
                disabled={offline}
                onPress={() => router.push(to(`/history/client-manager?sessionId=${session.id}`))}
              />
            )
          ) : null}
          {offline ? (
            <Body muted testID="corrections-offline">
              Corrections need an internet connection.
            </Body>
          ) : null}
        </>
      ) : null}
    </Screen>
  );
}
