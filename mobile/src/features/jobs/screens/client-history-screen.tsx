import { Stack, useLocalSearchParams } from 'expo-router';

import { describeError } from '@/api/error-messages';
import { Banner, Body, ListCard, ListRow, QueryState, Screen } from '@/components/ui';
import { useAuth } from '@/features/auth/auth-provider';
import { formatDateTime } from '@/lib/company-time';

import { describeChange } from '../client-format';
import { useClientChanges, useJob } from '../hooks';
import { jobPermissions } from '../permissions';

/** A job's client and kind history, newest first (as the server orders it). */
export function ClientHistoryScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const jobId = Number(id);
  const { user } = useAuth();
  const job = useJob(jobId).data?.data;
  const allowed = job ? jobPermissions(user, job).canViewClientHistory : true;
  const query = useClientChanges(jobId, allowed);
  const rows = query.data?.results ?? [];

  return (
    <Screen refreshing={query.isRefetching} onRefresh={() => void query.refetch()}>
      <Stack.Screen
        options={{ title: job ? `Client history · ${job.job_number}` : 'Client history' }}
      />
      {!allowed ? (
        <Banner tone="danger">You can’t see this job’s client history.</Banner>
      ) : (
        <>
          <QueryState
            isLoading={query.isPending}
            error={query.error ? describeError(query.error) : null}
            empty={query.isSuccess && rows.length === 0}
            emptyText="The client has not been changed."
          />
          {rows.length ? (
            <ListCard testID="client-history">
              {rows.map((row) => (
                <ListRow
                  key={row.id}
                  testID={`change-${row.id}`}
                  title={describeChange(row)}
                  subtitle={[
                    formatDateTime(row.changed_at),
                    row.changed_by?.name ?? 'Unknown',
                    row.reason ? `Reason: ${row.reason}` : 'No reason given',
                  ].join(' · ')}
                />
              ))}
            </ListCard>
          ) : null}
          <Body muted testID="history-note">
            Old rows show each client’s current name: if a client was renamed, earlier entries show
            the new name.
          </Body>
        </>
      )}
    </Screen>
  );
}
