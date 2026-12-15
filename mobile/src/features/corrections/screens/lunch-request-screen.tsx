import { Stack, useLocalSearchParams } from 'expo-router';

import { describeError } from '@/api/error-messages';
import { QueryState, Screen } from '@/components/ui';
import { useMySession } from '@/features/timekeeping/hooks';

import { LunchForm } from '../components/lunch-form';

/** An employee asks to change the lunch of one of their own workdays (online only). */
export function RequestLunchScreen() {
  const { sessionId } = useLocalSearchParams<{ sessionId: string }>();
  const query = useMySession(Number(sessionId));
  const session = query.data?.data;
  return (
    <Screen>
      <Stack.Screen options={{ title: 'Change lunch' }} />
      <QueryState
        isLoading={query.isPending}
        error={query.error ? describeError(query.error) : null}
      />
      {session ? (
        <LunchForm
          mode="request"
          target={{
            sessionId: session.id,
            workDate: session.work_date,
            label: `${session.job.job_number} · ${session.job.name}`,
            effective: session.workday?.lunch ?? null,
            recorded: session.workday?.recorded_lunch ?? null,
          }}
        />
      ) : null}
    </Screen>
  );
}
