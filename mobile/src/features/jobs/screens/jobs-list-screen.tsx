import { useQueryClient } from '@tanstack/react-query';
import { useRouter } from 'expo-router';
import { useState } from 'react';

import { describeError } from '@/api/error-messages';
import { CacheStatus } from '@/components/cache-status';
import {
  Body,
  Button,
  Card,
  ListCard,
  Heading,
  ListRow,
  QueryState,
  Screen,
  Segmented,
  TextField,
} from '@/components/ui';
import { useAuth } from '@/features/auth/auth-provider';
import { Capability, useCan, useRolePath } from '@/features/auth/capabilities';
import { formatDateTime } from '@/lib/company-time';

import { ClientPicker, type ClientChoice } from '../components/client-picker';
import { JobRow } from '../components/job-row';
import { useJobsToClassify } from './classify-jobs-screen';
import { useAssignedJobs, useJobList, useMyAssignmentHistory, useVisibleJobs } from '../hooks';
import type { Job, JobKind, JobStatus } from '../schemas';
import { TERMS } from '@/i18n/labels';

/**
 * - Managers and Admins: search every job.
 * - LeadHands: every job (to find one to join), the jobs they are assigned to
 *   or lead (cached offline), and their assignment history.
 * - Employees: their assigned jobs and the jobs they created (cached offline).
 */
export function JobsListScreen() {
  const can = useCan();
  if (can(Capability.assignmentsManage)) return <ManagerJobs />;
  if (can(Capability.jobsViewAny)) return <LeadHandJobs />;
  return <EmployeeJobs />;
}

function useRefreshJobs() {
  const queryClient = useQueryClient();
  return () => {
    void queryClient.invalidateQueries({ queryKey: ['jobs'] });
    void queryClient.invalidateQueries({ queryKey: ['assignments'] });
  };
}

function NewJobButton() {
  const can = useCan();
  const to = useRolePath();
  const router = useRouter();
  if (!can(Capability.jobsCreate)) return null;
  return (
    <Button
      label="New job"
      variant="secondary"
      testID="new-job"
      onPress={() => router.push(to('/jobs/new'))}
    />
  );
}

function JobList({ jobs, showUnassigned = false }: { jobs: Job[]; showUnassigned?: boolean }) {
  const router = useRouter();
  const to = useRolePath();
  if (jobs.length === 0) return null;
  return (
    <ListCard>
      {jobs.map((job) => (
        <JobRow
          key={job.id}
          job={job}
          showUnassigned={showUnassigned}
          onPress={() => router.push(to(`/jobs/${job.id}`))}
        />
      ))}
    </ListCard>
  );
}

/** "Jobs to classify (N)": client jobs with no client yet. Hidden when there are none. */
function ClassifyEntry() {
  const router = useRouter();
  const to = useRolePath();
  const { count } = useJobsToClassify();
  if (count === 0) return null;
  return (
    <Button
      label={`Jobs to classify (${count})`}
      variant="secondary"
      testID="jobs-to-classify"
      onPress={() => router.push(to('/jobs/classify'))}
    />
  );
}

function ManagerJobs() {
  const refresh = useRefreshJobs();
  return (
    <Screen refreshing={false} onRefresh={refresh}>
      <NewJobButton />
      <ClassifyEntry />
      <CompanyJobs filterable />
    </Screen>
  );
}

type LeadHandTab = 'all' | 'assigned' | 'lead' | 'history';

function LeadHandJobs() {
  const refresh = useRefreshJobs();
  const [tab, setTab] = useState<LeadHandTab>('all');
  return (
    <Screen refreshing={false} onRefresh={refresh}>
      <NewJobButton />
      <Segmented
        value={tab}
        onChange={setTab}
        options={[
          { value: 'all', label: 'All jobs' },
          { value: 'assigned', label: 'Assigned' },
          { value: 'lead', label: 'I lead' },
          { value: 'history', label: 'History' },
        ]}
      />
      {tab === 'all' ? (
        <>
          <Body muted>Open a job to see its details or join it as a crew member.</Body>
          <CompanyJobs showUnassigned />
        </>
      ) : null}
      {tab === 'assigned' ? <AssignedJobs leadOnly={false} /> : null}
      {tab === 'lead' ? <AssignedJobs leadOnly /> : null}
      {tab === 'history' ? <AssignmentHistory /> : null}
    </Screen>
  );
}

function EmployeeJobs() {
  const { user } = useAuth();
  const refresh = useRefreshJobs();
  const query = useVisibleJobs();
  const jobs = query.data?.data ?? [];
  const assigned = jobs.filter((job) => job.viewer.my_assignment_id !== null);
  // Jobs an Employee creates have no LeadHand and no crew until a Manager staffs them.
  const created = jobs.filter(
    (job) => job.viewer.my_assignment_id === null && job.created_by?.id === user?.id,
  );

  return (
    <Screen refreshing={query.isRefetching} onRefresh={refresh}>
      <CacheStatus cached={query.data} />
      <NewJobButton />
      <QueryState
        isLoading={query.isPending}
        error={query.error && !query.data ? describeError(query.error) : null}
      />
      {query.data ? (
        <>
          <Heading>Assigned to you</Heading>
          {assigned.length ? (
            <JobList jobs={assigned} />
          ) : (
            <Body muted>You are not assigned to any jobs.</Body>
          )}
        </>
      ) : null}
      {created.length ? (
        <>
          <Heading>Created by you</Heading>
          <Body muted>
            Not assigned to you. A Manager designates the {TERMS.crewLeader} and assigns the crew.
          </Body>
          <JobList jobs={created} />
        </>
      ) : null}
    </Screen>
  );
}

function AssignedJobs({ leadOnly }: { leadOnly: boolean }) {
  const query = useAssignedJobs();
  const jobs = (query.data?.data ?? []).filter((job) => !leadOnly || job.viewer.manages_job);
  return (
    <>
      <CacheStatus cached={query.data} />
      <QueryState
        isLoading={query.isPending}
        error={query.error && !query.data ? describeError(query.error) : null}
        empty={query.isSuccess && jobs.length === 0}
        emptyText={leadOnly ? 'You do not lead any jobs.' : 'You are not assigned to any jobs.'}
      />
      <JobList jobs={jobs} />
    </>
  );
}

const ASSIGNMENT_STATUS: Record<string, string> = {
  active: 'Active',
  ended: 'Ended',
  cancelled: 'Cancelled',
};

function AssignmentHistory() {
  const { user } = useAuth();
  const query = useMyAssignmentHistory();
  const assignments = query.data ?? [];
  return (
    <>
      <QueryState
        isLoading={query.isPending}
        error={query.error ? describeError(query.error) : null}
        empty={query.isSuccess && assignments.length === 0}
        emptyText="No assignments yet."
      />
      {assignments.length ? (
        <ListCard>
          {assignments.map((a) => (
            <ListRow
              key={a.id}
              testID={`my-assignment-${a.id}`}
              title={`${a.job.job_number} · ${a.job.name}`}
              subtitle={[
                ASSIGNMENT_STATUS[a.status] ?? a.status,
                a.is_lead_hand ? TERMS.crewLeader : null,
                `since ${formatDateTime(a.assigned_at)}`,
                a.assigned_by?.id === user?.id ? 'joined yourself' : null,
              ]
                .filter(Boolean)
                .join(' · ')}
            />
          ))}
        </ListCard>
      ) : null}
    </>
  );
}

const STATUS_FILTERS: { value: JobStatus | 'all'; label: string }[] = [
  { value: 'active', label: 'Active' },
  { value: 'planned', label: 'Planned' },
  { value: 'on_hold', label: 'On hold' },
  { value: 'all', label: 'All' },
];

/** Company-wide search (online only). */
function CompanyJobs({
  showUnassigned = false,
  filterable = false,
}: {
  showUnassigned?: boolean;
  filterable?: boolean;
}) {
  const [search, setSearch] = useState('');
  const [status, setStatus] = useState<JobStatus | 'all'>('active');
  const [showFilters, setShowFilters] = useState(false);
  const [client, setClient] = useState<ClientChoice | null>(null);
  const [kind, setKind] = useState<JobKind | 'all'>('all');
  const [noClient, setNoClient] = useState(false);
  const query = useJobList(
    {
      search: search.trim() || undefined,
      status: status === 'all' ? undefined : status,
      ...(filterable && client ? { client_id: client.id } : {}),
      ...(filterable && kind !== 'all' ? { kind } : {}),
      ...(filterable && noClient ? { client_pending: true } : {}),
    },
    true,
  );
  const jobs = query.data?.results ?? [];

  return (
    <>
      <TextField
        label="Search"
        placeholder="Job number or name"
        value={search}
        onChangeText={setSearch}
        autoCapitalize="none"
      />
      <Segmented value={status} onChange={setStatus} options={STATUS_FILTERS} />
      {filterable ? (
        <>
          <Button
            label={showFilters ? 'Hide filters' : 'Filters'}
            variant="secondary"
            testID="toggle-filters"
            onPress={() => setShowFilters((now) => !now)}
          />
          {showFilters ? (
            <Card testID="job-filters">
              <Heading>Kind</Heading>
              <Segmented
                value={kind}
                onChange={setKind}
                options={[
                  { value: 'all', label: 'All' },
                  { value: 'client', label: 'Client jobs' },
                  { value: 'internal', label: 'Internal' },
                ]}
              />
              <Segmented
                value={noClient ? 'none' : 'any'}
                onChange={(value) => setNoClient(value === 'none')}
                options={[
                  { value: 'any', label: 'Any client status' },
                  { value: 'none', label: 'No client yet' },
                ]}
              />
              <Heading>Client</Heading>
              <ClientPicker value={client} onChange={setClient} noneLabel="Any client" />
            </Card>
          ) : null}
        </>
      ) : null}
      <QueryState
        isLoading={query.isPending}
        error={query.error ? describeError(query.error) : null}
        empty={query.isSuccess && jobs.length === 0}
        emptyText="No jobs match."
      />
      <JobList jobs={jobs} showUnassigned={showUnassigned} />
      {query.data && query.data.count > jobs.length ? (
        <Body muted>
          Showing {jobs.length} of {query.data.count}. Refine the search to narrow the list.
        </Body>
      ) : null}
    </>
  );
}
