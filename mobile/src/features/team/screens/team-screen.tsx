import { useQuery } from '@tanstack/react-query';
import { useRouter } from 'expo-router';
import { useState } from 'react';

import { describeError } from '@/api/error-messages';
import { CacheStatus } from '@/components/cache-status';
import {
  Avatar,
  Banner,
  Card,
  EmptyState,
  KeyValue,
  ListCard,
  ListRow,
  QueryState,
  Screen,
  SectionHeader,
  StatusDot,
  TextField,
} from '@/components/ui';
import { Capability, useCan, useRolePath } from '@/features/auth/capabilities';
import { ROLE_LABELS, roleSchema } from '@/features/auth/schemas';
import { searchEmployees } from '@/features/jobs/api';
import { useAssignedJobs } from '@/features/jobs/hooks';
import type { Job } from '@/features/jobs/schemas';
import { listStaffSessions } from '@/features/timekeeping/api';
import { useCrew } from '@/features/timekeeping/hooks';
import { formatTime } from '@/lib/company-time';
import { TERMS } from '@/i18n/labels';

/**
 * Managers and Admins: the company directory (no pay data) with who is on
 * site now. LeadHands: the crews of the jobs they manage. Employees have no
 * Team screen; the server refuses these endpoints to them anyway.
 */
export function TeamScreen() {
  const can = useCan();
  if (can(Capability.employeesViewAny)) return <Directory />;
  if (can(Capability.attendanceViewCrew)) return <MyCrews />;
  return (
    <Screen>
      <Banner tone="danger">You do not have access to the team directory.</Banner>
    </Screen>
  );
}

function Directory() {
  const [search, setSearch] = useState('');
  const term = search.trim();
  const employees = useQuery({
    queryKey: ['employees', { search: term, is_active: true }],
    queryFn: () => searchEmployees({ search: term || undefined, is_active: true }),
  });
  const total = useQuery({
    queryKey: ['employees', { is_active: true }],
    queryFn: () => searchEmployees({ is_active: true }),
  });
  // Open sessions say who is clocked in right now, and where.
  const open = useQuery({
    queryKey: ['timekeeping', 'staff', 'open', 'team'],
    queryFn: () => listStaffSessions('all', { session_status: 'open', page_size: 100 }),
  });
  const onSite = new Map(
    (open.data?.results ?? []).map((session) => [session.employee.id, session.job.job_number]),
  );
  const people = employees.data?.results ?? [];

  return (
    <Screen
      refreshing={employees.isRefetching || open.isRefetching}
      onRefresh={() => {
        void employees.refetch();
        void total.refetch();
        void open.refetch();
      }}
    >
      <Card>
        <KeyValue
          label="On site now"
          value={open.data && total.data ? `${open.data.count} of ${total.data.count}` : '—'}
          testID="team-on-site"
        />
      </Card>
      <TextField
        label="Search"
        placeholder="Name or employee number"
        value={search}
        onChangeText={setSearch}
        autoCapitalize="none"
      />
      <QueryState
        isLoading={employees.isPending}
        error={employees.error ? describeError(employees.error) : null}
        empty={employees.isSuccess && people.length === 0}
        emptyText="No matching employees."
      />
      {open.error ? <Banner tone="warning">On-site status is unavailable right now.</Banner> : null}
      <ListCard testID="team-directory">
        {people.map((employee) => {
          const job = onSite.get(employee.id);
          const role = employee.account
            ? ROLE_LABELS[roleSchema.parse(employee.account.role)]
            : 'No app account';
          return (
            <ListRow
              key={employee.id}
              testID={`team-employee-${employee.id}`}
              left={<Avatar name={employee.name} />}
              title={employee.name}
              subtitle={[role, employee.employee_number, job ? `On site · ${job}` : null]
                .filter(Boolean)
                .join(' · ')}
              right={<StatusDot on={Boolean(job)} label={job ? 'On site' : 'Not clocked in'} />}
            />
          );
        })}
      </ListCard>
      {employees.data && employees.data.count > people.length ? (
        <EmptyState
          title={`Showing ${people.length} of ${employees.data.count}`}
          message="Search to narrow the list."
        />
      ) : null}
    </Screen>
  );
}

function MyCrews() {
  const assigned = useAssignedJobs();
  const managed = (assigned.data?.data ?? []).filter((job) => job.viewer.manages_job);

  return (
    <Screen refreshing={assigned.isRefetching} onRefresh={() => void assigned.refetch()}>
      <CacheStatus cached={assigned.data} />
      <QueryState
        isLoading={assigned.isPending}
        error={assigned.error && !assigned.data ? describeError(assigned.error) : null}
      />
      {assigned.isSuccess && managed.length === 0 ? (
        <EmptyState
          testID="team-no-crews"
          title="No crews to show"
          message={`You see the crew of jobs where you are the designated ${TERMS.crewLeader} and actively assigned.`}
        />
      ) : null}
      {managed.map((job) => (
        <CrewCard key={job.id} job={job} />
      ))}
    </Screen>
  );
}

function CrewCard({ job }: { job: Job }) {
  const router = useRouter();
  const to = useRolePath();
  const crew = useCrew(job.id);
  const members = crew.data?.data.crew ?? [];
  const here = members.filter((m) => m.open_session?.job.id === job.id).length;

  return (
    <>
      <SectionHeader>
        {job.job_number} · {job.name}
      </SectionHeader>
      <QueryState
        isLoading={crew.isPending}
        error={crew.error && !crew.data ? describeError(crew.error) : null}
      />
      <ListCard testID={`team-crew-${job.id}`}>
        {members.map((member) => {
          const session = member.open_session;
          const where = !session
            ? 'Not clocked in'
            : session.job.id === job.id
              ? `Clocked in here${session.clock_in_at ? ` since ${formatTime(session.clock_in_at)}` : ''}`
              : `Clocked in at ${session.job.job_number}`;
          return (
            <ListRow
              key={member.employee.id}
              left={<Avatar name={member.employee.name} />}
              title={member.employee.name}
              subtitle={`${where}${member.employee.has_account ? '' : ' · no app account'}`}
              right={<StatusDot on={member.clocked_in} label={where} />}
            />
          );
        })}
        <ListRow
          testID={`team-open-crew-${job.id}`}
          title={`Crew and group clock · ${here} of ${members.length} here`}
          onPress={() => router.push(to(`/jobs/${job.id}/crew`))}
        />
      </ListCard>
    </>
  );
}
