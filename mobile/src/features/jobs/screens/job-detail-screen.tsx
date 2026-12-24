import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Stack, useLocalSearchParams, useRouter } from 'expo-router';
import { useState } from 'react';

import { describeError } from '@/api/error-messages';
import { CacheStatus } from '@/components/cache-status';
import {
  Banner,
  Body,
  Button,
  Card,
  Heading,
  QueryState,
  Screen,
  StatusBadge,
} from '@/components/ui';
import { useAuth } from '@/features/auth/auth-provider';
import { useRolePath } from '@/features/auth/capabilities';
import { useNetworkStatus } from '@/hooks/use-network-status';

import { selfAssign } from '../api';
import { jobKeys, useAssignedJobs, useJob } from '../hooks';
import { jobPermissions } from '../permissions';
import { JOB_KIND_LABELS, JOB_STATUS_LABELS, type Job } from '../schemas';
import { TERMS } from '@/i18n/labels';

export function JobDetailScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const jobId = Number(id);
  const query = useJob(jobId);
  const assigned = useAssignedJobs();

  // Offline and never opened before: fall back to the cached assigned-jobs list.
  const fallback = assigned.data?.data.find((job) => job.id === jobId);
  const job = query.data?.data ?? (query.isError ? fallback : undefined);

  return (
    <Screen refreshing={query.isRefetching} onRefresh={() => void query.refetch()}>
      <Stack.Screen options={{ title: job?.job_number ?? 'Job' }} />
      <CacheStatus cached={query.data ?? (fallback ? assigned.data : undefined)} />
      <QueryState
        isLoading={query.isPending}
        error={!job && query.error ? describeError(query.error) : null}
      />
      {job ? <JobDetails job={job} /> : null}
    </Screen>
  );
}

function JobDetails({ job }: { job: Job }) {
  const { user } = useAuth();
  const router = useRouter();
  const to = useRolePath();
  const allowed = jobPermissions(user, job);
  const { isOnline } = useNetworkStatus();
  const dates = [job.start_date, job.end_date].some(Boolean)
    ? `${job.start_date ?? 'No start date'} → ${job.end_date ?? 'no end date'}`
    : 'No dates set';

  return (
    <>
      <Card>
        <Heading>{job.name}</Heading>
        <Body>Status: {JOB_STATUS_LABELS[job.status]}</Body>
        {job.address ? <Body>{job.address}</Body> : null}
        <Body muted>{dates}</Body>
        <Body>
          {TERMS.crewLeader}: {job.lead_hand?.name ?? 'None designated'}
        </Body>
        <Body muted>
          {job.geofence.configured
            ? `Site location ${job.geofence.latitude}, ${job.geofence.longitude} · radius ${
                job.geofence.radius_meters ?? 100
              } m`
            : 'No site location set: punches are not checked against a geofence.'}
        </Body>
      </Card>

      <Card testID="client-section">
        <Heading>Client</Heading>
        <Body testID="job-kind">Kind: {JOB_KIND_LABELS[job.kind]}</Body>
        {job.kind === 'internal' ? (
          <Body muted testID="job-client">
            No client: an internal job is never invoiced.
          </Body>
        ) : job.client ? (
          <>
            <Body testID="job-client">Client: {job.client.name}</Body>
            {job.client.uses_client_managers ? (
              <Body muted testID="job-client-managers">
                Client Managers:{' '}
                {job.client_managers?.length
                  ? job.client_managers.map((manager) => manager.name).join(', ')
                  : 'none active'}
              </Body>
            ) : (
              <Body muted testID="job-client-managers">
                This client does not use Client Managers.
              </Body>
            )}
          </>
        ) : (
          <>
            <Body testID="job-client">Client: No client yet</Body>
            <StatusBadge label="Needs a client" tone="warning" testID="client-pending-badge" />
          </>
        )}
        <Body muted testID="job-site">
          Site: {job.site || 'Not set'}
        </Body>
        {allowed.canChangeClient ? (
          <>
            {isOnline === false ? (
              <Body muted testID="change-client-offline-note">
                Changing the client needs an internet connection.
              </Body>
            ) : null}
            <Button
              label="Change client"
              variant="secondary"
              testID="change-client"
              disabled={isOnline === false}
              onPress={() => router.push(to(`/jobs/${job.id}/client`))}
            />
          </>
        ) : null}
        {allowed.canViewClientHistory ? (
          <Button
            label="Client history"
            variant="secondary"
            testID="client-history-button"
            onPress={() => router.push(to(`/jobs/${job.id}/client-history`))}
          />
        ) : null}
      </Card>

      {job.can_view_notes ? (
        <Card testID="notes-section">
          <Heading>Notes ({job.notes_count})</Heading>
          <Button
            label="Open notes"
            variant="secondary"
            testID="open-notes"
            onPress={() => router.push(to(`/jobs/${job.id}/notes`))}
          />
        </Card>
      ) : null}

      <Card>
        {job.viewer.manages_job ? (
          <Body>You lead this job.</Body>
        ) : job.viewer.my_assignment_id ? (
          <Body>You are assigned to this job.</Body>
        ) : job.created_by?.id === user?.id ? (
          <Body muted>
            You created this job but are not assigned to it. A Manager designates the{' '}
            {TERMS.crewLeader} and assigns the crew.
          </Body>
        ) : (
          <Body muted>You are not assigned to this job.</Body>
        )}
        {job.status !== 'active' ? (
          <Body muted>Clock-in is only possible while the job is active.</Body>
        ) : null}
      </Card>

      {allowed.canSelfAssign ? <SelfAssign job={job} /> : null}
      {allowed.canRecordCrew ? (
        <Button
          label="Crew and group clock"
          testID="open-crew"
          onPress={() => router.push(to(`/jobs/${job.id}/crew`))}
        />
      ) : null}
      {allowed.canViewAssignments ? (
        <Button
          label={
            allowed.canManageAssignments ? 'Manage assignments' : `${TERMS.crewLeader} assignments`
          }
          variant="secondary"
          testID="open-assignments"
          onPress={() => router.push(to(`/jobs/${job.id}/assignments`))}
        />
      ) : null}
      {allowed.canViewAttendance ? (
        <Button
          label="Attendance for this job"
          variant="secondary"
          testID="open-attendance"
          onPress={() =>
            router.push(
              to(`/attendance?jobId=${job.id}&jobNumber=${encodeURIComponent(job.job_number)}`),
            )
          }
        />
      ) : null}
      {allowed.canDesignateLeadHand ? (
        <Button
          label={`Change ${TERMS.crewLeader}`}
          variant="secondary"
          testID="open-lead-hand"
          onPress={() => router.push(to(`/jobs/${job.id}/lead-hand`))}
        />
      ) : null}
      {allowed.canEdit ? (
        <Button
          label="Edit job"
          variant="secondary"
          testID="edit-job"
          onPress={() => router.push(to(`/jobs/${job.id}/edit`))}
        />
      ) : null}
    </>
  );
}

/**
 * A LeadHand joins the job as an ordinary crew member. Online only, and never
 * optimistic: the job shows as assigned only after the server accepts it.
 */
function SelfAssign({ job }: { job: Job }) {
  const queryClient = useQueryClient();
  const { isOnline } = useNetworkStatus();
  const [message, setMessage] = useState<{ tone: 'success' | 'danger'; text: string } | null>(null);
  const mutation = useMutation({
    mutationFn: () => selfAssign(job.id),
    onMutate: () => setMessage(null),
    onSuccess: async ({ results }) => {
      const [result] = results;
      setMessage(
        result?.status === 'assigned'
          ? {
              tone: 'success',
              text: `You joined ${job.job_number} as a crew member. You can now clock in here.`,
            }
          : { tone: 'danger', text: result?.message ?? 'You were not assigned.' },
      );
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: jobKeys.all }),
        queryClient.invalidateQueries({ queryKey: ['assignments'] }),
      ]);
    },
    onError: (error) => setMessage({ tone: 'danger', text: describeError(error) }),
  });
  const offline = isOnline === false;

  return (
    <Card>
      <Heading>Join this job</Heading>
      <Body muted>
        You are added as a crew member only. Your crew is not moved, and you do not become the
        {TERMS.crewLeader} of this job.
      </Body>
      {message ? (
        <Banner tone={message.tone} testID="self-assign-result">
          {message.text}
        </Banner>
      ) : null}
      {offline ? <Body muted>Joining a job needs an internet connection.</Body> : null}
      <Button
        label="Assign myself to this job"
        testID="self-assign"
        busy={mutation.isPending}
        disabled={offline}
        onPress={() => mutation.mutate()}
      />
    </Card>
  );
}
