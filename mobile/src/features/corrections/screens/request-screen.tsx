import { Stack, useLocalSearchParams } from 'expo-router';

import { describeError } from '@/api/error-messages';
import { QueryState, Screen } from '@/components/ui';
import { effectiveClockIn, effectiveClockOut } from '@/features/timekeeping/schemas';
import { useMySession } from '@/features/timekeeping/hooks';

import { CorrectionForm } from '../components/correction-form';

/** An employee asks to correct one of their own sessions (online only). */
export function RequestCorrectionScreen() {
  const { sessionId } = useLocalSearchParams<{ sessionId: string }>();
  const query = useMySession(Number(sessionId));
  const session = query.data?.data;
  return (
    <Screen>
      <Stack.Screen options={{ title: 'Request correction' }} />
      <QueryState
        isLoading={query.isPending}
        error={query.error ? describeError(query.error) : null}
      />
      {session ? (
        <CorrectionForm
          mode="request"
          target={{
            id: session.id,
            label: `${session.job.job_number} · ${session.job.name}`,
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
