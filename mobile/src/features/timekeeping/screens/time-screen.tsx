import { useRouter } from 'expo-router';
import { useState } from 'react';
import { Alert, StyleSheet, Text, View } from 'react-native';

import { describeError } from '@/api/error-messages';
import { CacheStatus } from '@/components/cache-status';
import {
  Banner,
  Body,
  Button,
  Card,
  colors,
  Heading,
  KeyValue,
  ListCard,
  ListRow,
  QueryState,
  Screen,
  SectionHeader,
  StatusBadge,
} from '@/components/ui';
import { useAuth } from '@/features/auth/auth-provider';
import { useRolePath } from '@/features/auth/capabilities';
import { useAssignedJobs, useMyAssignments } from '@/features/jobs/hooks';
import {
  JOB_STATUS_LABELS,
  type Assignment,
  type ClientManagerOption,
} from '@/features/jobs/schemas';
import { useNetworkStatus } from '@/hooks/use-network-status';
import { useNow } from '@/hooks/use-now';
import {
  formatDateTime,
  formatElapsed,
  formatHours,
  formatTime,
  nowIso,
  weekdayOf,
  weekStart,
  workDateFor,
} from '@/lib/company-time';
import { capturePunchLocation } from '@/lib/location';

import type { AttendanceView } from '../attendance-state';
import { SyncStatus } from '../components/sync-status';
import { clientManagersToAsk } from '@/features/jobs/client-managers';

import { ClientManagerDialog } from '../components/client-manager-question';
import { TravelDialog } from '../components/travel-question';
import { clockInWarnings } from '../eligibility';
import { newPunch, useAttendanceView, useMySessions, usePunch, useWeekSessions } from '../hooks';
import { LUNCH_LABELS, toLocationPayload, type Lunch } from '../punch-events';
import { noticeForPunch, noticeForSwitch, type Notice } from '../punch-messages';

/** Resolves with the explicit choice, or null when cancelled. */
export function askLunch(): Promise<Lunch | null> {
  return new Promise((resolve) =>
    Alert.alert(
      'Finish your workday?',
      'Was your lunch paid or unpaid?',
      [
        { text: 'Cancel', style: 'cancel', onPress: () => resolve(null) },
        { text: LUNCH_LABELS.unpaid, onPress: () => resolve('unpaid') },
        { text: LUNCH_LABELS.paid, onPress: () => resolve('paid') },
      ],
      { cancelable: true, onDismiss: () => resolve(null) },
    ),
  );
}

function confirm(title: string, message: string, action: string): Promise<boolean> {
  return new Promise((resolve) =>
    Alert.alert(title, message, [
      { text: 'Cancel', style: 'cancel', onPress: () => resolve(false) },
      { text: action, onPress: () => resolve(true) },
    ]),
  );
}

/** Clock in, clock out and switch jobs. Works offline from cached assignments. */
export function TimeScreen() {
  const { user } = useAuth();
  if (!user?.employee) {
    return (
      <Screen>
        <Banner tone="warning">
          No employee record is linked to your account, so you cannot record attendance. Ask a
          manager to link one.
        </Banner>
      </Screen>
    );
  }
  return <TimeClock />;
}

function TimeClock() {
  const assignments = useMyAssignments();
  const assignedJobs = useAssignedJobs();
  const { view, status, ready } = useAttendanceView();
  const punch = usePunch();
  const [busy, setBusy] = useState<string | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [travelAsk, setTravelAsk] = useState<{
    prompt: string;
    resolve: (minutes: number | null) => void;
  } | null>(null);
  const [managerAsk, setManagerAsk] = useState<{
    managers: ClientManagerOption[];
    prompt: string;
    resolve: (answer: { id: number | null } | null) => void;
  } | null>(null);

  const active = uniqueByJob(assignments.data?.data ?? []);
  const jobsById = new Map((assignedJobs.data?.data ?? []).map((job) => [job.id, job]));
  const label = (jobId: number) => {
    const job =
      jobsById.get(jobId) ??
      active.find((a) => a.job.id === jobId)?.job ??
      (status.data?.data.open_session?.job.id === jobId ? status.data.data.open_session.job : null);
    return job ? `${job.job_number} · ${job.name}` : `job #${jobId}`;
  };

  async function capture() {
    const capturedAt = nowIso();
    setBusy('Getting your location…');
    const location = toLocationPayload(await capturePunchLocation());
    setBusy('Saving…');
    return { capturedAt, location };
  }

  async function run(task: () => Promise<Notice>) {
    setNotice(null);
    try {
      setNotice(await task());
    } catch (error) {
      setNotice({ tone: 'danger', text: describeError(error) });
    } finally {
      setBusy(null);
    }
  }

  async function confirmClockIn(jobId: number): Promise<boolean> {
    const warnings = clockInWarnings({
      assignment: active.find((a) => a.job.id === jobId),
      job: jobsById.get(jobId),
      workDate: workDateFor(new Date()),
    });
    if (warnings.length === 0) return true;
    return confirm(
      'Clock in anyway?',
      `${warnings.join('\n')}\n\nThe server checks every punch and may refuse it.`,
      'Clock in',
    );
  }

  /**
   * "Which Client Manager is this for?", asked before a clock-in is confirmed (never at
   * clock-out) from the cached job, so it works offline. Resolves with the choice (``id`` null =
   * "Not sure"), with ``{ id: undefined }`` when the job's client uses no Client Managers (no
   * question, nothing sent), or with null when cancelled.
   */
  function askClientManager(jobId: number): Promise<{ id: number | null | undefined } | null> {
    const managers = clientManagersToAsk(
      active.find((a) => a.job.id === jobId)?.job ?? jobsById.get(jobId),
    );
    if (managers.length === 0) return Promise.resolve({ id: undefined });
    return new Promise((resolve) =>
      setManagerAsk({
        managers,
        prompt: `Which Client Manager is this for? (${label(jobId)})`,
        resolve,
      }),
    );
  }

  function answerManager(id: number | null | 'cancel') {
    managerAsk?.resolve(id === 'cancel' ? null : { id });
    setManagerAsk(null);
  }

  async function clockIn(jobId: number) {
    const manager = await askClientManager(jobId);
    if (manager === null || !(await confirmClockIn(jobId))) return;
    await run(async () => {
      const { capturedAt, location } = await capture();
      const [outcome] = await punch([
        newPunch({
          action_type: 'clock_in',
          job_id: jobId,
          captured_at: capturedAt,
          location,
          ...(manager.id !== undefined ? { client_manager_id: manager.id } : {}),
        }),
      ]);
      return noticeForPunch(outcome!, label);
    });
  }

  /** Asked at every clock-out, before any lunch question. Null when cancelled. */
  function askTravel(jobId: number): Promise<number | null> {
    return new Promise((resolve) =>
      setTravelAsk({ prompt: `How long did the travel to ${label(jobId)} take?`, resolve }),
    );
  }

  function answerTravel(minutes: number | null) {
    travelAsk?.resolve(minutes);
    setTravelAsk(null);
  }

  /** Ends the session. With ``lunch`` it also finishes the workday; without it, it never does. */
  async function clockOut(jobId: number, travel: number, lunch?: Lunch) {
    await run(async () => {
      const { capturedAt, location } = await capture();
      const [outcome] = await punch([
        newPunch({
          action_type: 'clock_out',
          job_id: jobId,
          captured_at: capturedAt,
          location,
          travel_minutes: travel,
          ...(lunch ? { finish_workday: { lunch } } : {}),
        }),
      ]);
      return noticeForPunch(outcome!, label);
    });
  }

  async function clockOutOfJob(jobId: number) {
    const travel = await askTravel(jobId);
    if (travel !== null) await clockOut(jobId, travel);
  }

  /** The lunch question is asked only here, never for a job switch. No default. */
  async function finishWorkday(jobId: number) {
    const travel = await askTravel(jobId);
    if (travel === null) return;
    const lunch = await askLunch();
    if (lunch) await clockOut(jobId, travel, lunch);
  }

  async function switchTo(fromJobId: number, toJobId: number) {
    const ok = await confirm(
      'Switch jobs?',
      `Clock out of ${label(fromJobId)} and clock in to ${label(toJobId)} now.`,
      'Switch',
    );
    if (!ok) return;
    const travel = await askTravel(fromJobId);
    if (travel === null) return;
    // The clock-in half is for the new job: ask for its Client Manager (never at clock-out).
    const manager = await askClientManager(toJobId);
    if (manager === null || !(await confirmClockIn(toJobId))) return;
    await run(async () => {
      const { capturedAt, location } = await capture();
      // One instant for both: the server processes the clock-out first (Q13).
      const outcomes = await punch([
        newPunch({
          action_type: 'clock_out',
          job_id: fromJobId,
          captured_at: capturedAt,
          location,
          travel_minutes: travel,
        }),
        newPunch({
          action_type: 'clock_in',
          job_id: toJobId,
          captured_at: capturedAt,
          location,
          ...(manager.id !== undefined ? { client_manager_id: manager.id } : {}),
        }),
      ]);
      return noticeForSwitch([outcomes[0]!, outcomes[1]!], label);
    });
  }

  const open = view.open;
  const finished = open ? null : view.finished;
  const refreshing = assignments.isRefetching || status.isRefetching;

  return (
    <Screen
      refreshing={refreshing}
      onRefresh={() => {
        void assignments.refetch();
        void assignedJobs.refetch();
        void status.refetch();
      }}
    >
      <Card testID="today-card">
        <Heading>Today</Heading>
        {!ready ? (
          <QueryState isLoading error={null} />
        ) : open ? (
          <>
            <View style={styles.clockRow}>
              <View style={styles.clockState}>
                <Text style={styles.clockLabel}>Clocked in</Text>
                <Text style={styles.clockSub}>{label(open.jobId)}</Text>
                <Text style={styles.clockSub}>
                  Since {open.since ? formatTime(open.since) : 'unknown'}
                  {open.since ? <Elapsed since={open.since} /> : null}
                  {view.provisional ? ' · not sent yet' : ''}
                </Text>
              </View>
              <StatusBadge label="On the clock" tone="success" />
            </View>
            <Button
              label="Finish workday"
              variant="danger"
              testID="finish-workday"
              busy={Boolean(busy)}
              onPress={() => void finishWorkday(open.jobId)}
            />
            <Button
              label="Clock out of this job only"
              variant="secondary"
              testID="clock-out"
              busy={Boolean(busy)}
              onPress={() => void clockOutOfJob(open.jobId)}
            />
            <Body muted>
              Moving to another job? Use “Switch here” below, or clock out of this job only. Your
              workday stays open and you are not asked about lunch.
            </Body>
          </>
        ) : finished ? (
          <>
            <View style={styles.clockRow}>
              <View style={styles.clockState}>
                <Text style={styles.clockLabel}>Workday finished</Text>
                <Body testID="workday-finished">
                  Finished at {formatTime(finished.at)} · {LUNCH_LABELS[finished.lunch]}
                  {finished.provisional ? ' · not sent yet' : ''}
                </Body>
              </View>
              <StatusBadge label="Done" tone="neutral" />
            </View>
            <Body muted>
              You can&apos;t clock in again today. A finished workday can&apos;t be changed in the
              app yet; if it was finished by mistake, tell your Manager.
            </Body>
          </>
        ) : (
          <View style={styles.clockState}>
            <Text style={styles.clockLabel}>Not clocked in</Text>
            <Text style={styles.clockSub}>Choose a job below to clock in.</Text>
          </View>
        )}
        {status.error && !status.data ? (
          <Body muted>Could not load your status: {describeError(status.error)}</Body>
        ) : null}
        {busy ? <Body muted>{busy}</Body> : null}
      </Card>

      {open ? <StuckSession open={open} /> : null}

      {notice ? (
        <Banner tone={notice.tone} testID="punch-notice">
          {notice.text}
        </Banner>
      ) : null}
      {notice?.clockBackIn && !open ? (
        <Button
          label={`Clock back in to ${notice.clockBackIn.label}`}
          variant="secondary"
          testID="clock-back-in"
          disabled={Boolean(busy)}
          onPress={() => void clockIn(notice.clockBackIn!.jobId)}
        />
      ) : null}
      <SyncStatus />
      <CacheStatus cached={assignments.data} />

      <SectionHeader>Your jobs</SectionHeader>
      <QueryState
        isLoading={assignments.isPending}
        error={assignments.error && !assignments.data ? describeError(assignments.error) : null}
        empty={assignments.isSuccess && active.length === 0}
        emptyText="You are not assigned to any jobs. Ask your manager to assign you."
      />
      <ListCard>
        {active.map((assignment) => {
          const job = jobsById.get(assignment.job.id);
          const isCurrent = open?.jobId === assignment.job.id;
          const details = [
            job ? JOB_STATUS_LABELS[job.status] : null,
            assignment.start_date || assignment.end_date
              ? `${assignment.start_date ?? '…'} → ${assignment.end_date ?? '…'}`
              : null,
          ]
            .filter(Boolean)
            .join(' · ');
          return (
            <ListRow
              key={assignment.job.id}
              testID={`time-job-${assignment.job.id}`}
              title={`${assignment.job.job_number} · ${assignment.job.name}`}
              subtitle={details || undefined}
              right={
                isCurrent ? (
                  <StatusBadge label="Current" tone="success" />
                ) : finished ? null : (
                  <Button
                    compact
                    label={open ? 'Switch here' : 'Clock in'}
                    variant={open ? 'secondary' : 'primary'}
                    testID={`${open ? 'switch' : 'clock-in'}-${assignment.job.id}`}
                    disabled={Boolean(busy)}
                    onPress={() =>
                      void (open
                        ? switchTo(open.jobId, assignment.job.id)
                        : clockIn(assignment.job.id))
                    }
                  />
                )
              }
            />
          );
        })}
      </ListCard>

      <RecentAndWeek openSince={open?.since ?? null} />
      <ClientManagerDialog
        visible={managerAsk !== null}
        managers={managerAsk?.managers ?? []}
        prompt={managerAsk?.prompt}
        onAnswer={(id) => answerManager(id)}
        onCancel={() => answerManager('cancel')}
      />
      <TravelDialog
        visible={travelAsk !== null}
        prompt={travelAsk?.prompt}
        onAnswer={(minutes) => answerTravel(minutes)}
        onCancel={() => answerTravel(null)}
      />
    </Screen>
  );
}

/** An open session from an earlier work date, or open for more than this, looks forgotten. */
const STUCK_AFTER_MS = 16 * 3600 * 1000;

export function looksStuck(since: string, now: number, today: string): boolean {
  if (!since) return false;
  return workDateFor(new Date(since)) < today || now - Date.parse(since) > STUCK_AFTER_MS;
}

/**
 * A session that looks forgotten blocks the next clock-in. The employee can ask for
 * it to be closed at the real time (a correction a Manager or Admin approves); online
 * only. Not shown while the clock-in exists only on this phone (no session id yet).
 */
function StuckSession({ open }: { open: NonNullable<AttendanceView['open']> }) {
  const router = useRouter();
  const to = useRolePath();
  const { isOnline } = useNetworkStatus();
  const now = useNow(60_000);
  if (!looksStuck(open.since, now, workDateFor(new Date(now)))) return null;
  return (
    <Card testID="stuck-session">
      <Heading>Forgot to clock out?</Heading>
      <Body>
        You have been clocked in since {formatDateTime(open.since)}. If you finished earlier, ask
        for the session to be closed at the real time. A Manager or Admin approves it, and then you
        can clock in again.
      </Body>
      {open.sessionId === null ? (
        <Body muted>This clock-in has not reached the server yet. Try again once it syncs.</Body>
      ) : (
        <Button
          label="Request correction"
          variant="secondary"
          testID="stuck-request-correction"
          disabled={isOnline === false}
          onPress={() => router.push(to(`/history/correct?sessionId=${open.sessionId}`))}
        />
      )}
      {isOnline === false ? (
        <Body muted testID="corrections-offline">
          Corrections need an internet connection.
        </Body>
      ) : null}
    </Card>
  );
}

/** Live elapsed time of the open session, computed from its real clock-in time. */
function Elapsed({ since }: { since: string }) {
  const now = useNow(1000);
  return <Text style={styles.elapsed}> · {formatElapsed(now - Date.parse(since))}</Text>;
}

/** Recent sessions and this week's total, from the server (cached offline). */
function RecentAndWeek({ openSince }: { openSince: string | null }) {
  const router = useRouter();
  const to = useRolePath();
  const today = workDateFor(new Date());
  const monday = weekStart(today);
  const recent = useMySessions(1);
  const week = useWeekSessions(monday, today);
  const now = useNow(60_000);

  const sessions = recent.data?.data.results.slice(0, 5) ?? [];
  const weekSeconds =
    (week.data?.data ?? []).reduce((sum, s) => sum + (s.duration_seconds ?? 0), 0) +
    (openSince && workDateFor(new Date(openSince)) >= monday
      ? Math.max(0, (now - Date.parse(openSince)) / 1000)
      : 0);

  return (
    <>
      <SectionHeader>Recent entries</SectionHeader>
      <QueryState
        isLoading={recent.isPending}
        error={recent.error && !recent.data ? describeError(recent.error) : null}
        empty={recent.isSuccess && sessions.length === 0}
        emptyText="No attendance recorded yet."
      />
      <ListCard testID="recent-entries">
        {sessions.map((session) => (
          <ListRow
            key={session.id}
            testID={`recent-${session.id}`}
            title={`${weekdayOf(session.work_date)} · ${session.work_date}`}
            subtitle={`${session.job.job_number} · ${session.job.name}`}
            onPress={() => router.push(to(`/history/${session.id}`))}
            right={
              <Text style={styles.value}>
                {session.duration_seconds !== null ? formatHours(session.duration_seconds) : 'Open'}
              </Text>
            }
          />
        ))}
        {sessions.length ? (
          <ListRow
            testID="see-all-history"
            title="See all history"
            onPress={() => router.push(to('/history'))}
          />
        ) : null}
      </ListCard>

      <SectionHeader>This week</SectionHeader>
      <Card>
        <KeyValue
          label="Total hours logged"
          value={week.data ? formatHours(weekSeconds) : '—'}
          testID="week-hours"
        />
        <Body muted>
          From {monday}: actual attendance, including an open session. Payable hours (with lunch)
          are calculated by payroll.
        </Body>
      </Card>
    </>
  );
}

const styles = StyleSheet.create({
  clockRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 12,
  },
  clockState: { flex: 1, gap: 2 },
  clockLabel: { fontSize: 17, fontWeight: '700', color: colors.text },
  clockSub: { fontSize: 13, color: colors.muted, fontWeight: '500' },
  elapsed: { fontVariant: ['tabular-nums'], color: colors.text, fontWeight: '600' },
  value: { fontSize: 14.5, fontWeight: '700', color: colors.text, fontVariant: ['tabular-nums'] },
});

function uniqueByJob(assignments: Assignment[]): Assignment[] {
  const seen = new Set<number>();
  return assignments.filter((a) => {
    if (a.status !== 'active' || seen.has(a.job.id)) return false;
    seen.add(a.job.id);
    return true;
  });
}
