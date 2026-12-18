import { useQueryClient } from '@tanstack/react-query';
import { Stack, useLocalSearchParams } from 'expo-router';
import { useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { describeError } from '@/api/error-messages';
import { CacheStatus } from '@/components/cache-status';
import {
  Banner,
  Body,
  Button,
  Card,
  colors,
  Heading,
  QueryState,
  Screen,
  TextField,
} from '@/components/ui';
import { useAuth } from '@/features/auth/auth-provider';
import { useJob } from '@/features/jobs/hooks';
import { clientManagersToAsk } from '@/features/jobs/client-managers';
import { jobPermissions } from '@/features/jobs/permissions';
import type { ClientManagerOption } from '@/features/jobs/schemas';
import { submitPunch } from '@/features/timekeeping/api';
import { ClientManagerQuestion } from '@/features/timekeeping/components/client-manager-question';
import { SyncStatus } from '@/features/timekeeping/components/sync-status';
import { TravelQuestion } from '@/features/timekeeping/components/travel-question';
import { newPunch, timekeepingKeys, useCrew, usePunch } from '@/features/timekeeping/hooks';
import {
  LUNCH_LABELS,
  toLocationPayload,
  type Lunch,
  type PunchPayload,
} from '@/features/timekeeping/punch-events';
import { submitOnlineOnly, type PunchOutcome } from '@/features/timekeeping/punch-service';
import type { BatchResult, Crew } from '@/features/timekeeping/schemas';
import { formatTime, nowIso } from '@/lib/company-time';
import { capturePunchLocation } from '@/lib/location';
import { countOf, TERMS } from '@/i18n/labels';

type Member = Crew['crew'][number];
type Result =
  | { kind: 'batch'; batch: BatchResult }
  | { kind: 'message'; tone: 'info' | 'danger'; text: string };

/**
 * Group clock-in/out for one job (ADR 006). LeadHands may only use it on jobs
 * they manage, and their group punches work offline through the outbox.
 * Manager/Admin group punches are online-only (M7).
 */
export function CrewScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const jobId = Number(id);
  const { user } = useAuth();
  const job = useJob(jobId);
  const allowed = job.data ? jobPermissions(user, job.data.data) : null;

  return (
    <>
      <Stack.Screen options={{ title: job.data ? `Crew · ${job.data.data.job_number}` : 'Crew' }} />
      {job.isPending ? (
        <Screen>
          <QueryState isLoading error={null} />
        </Screen>
      ) : !allowed?.canRecordCrew ? (
        <Screen>
          <Banner tone="danger">
            {job.error && !job.data
              ? describeError(job.error)
              : `Only the ${TERMS.crewLeader} who manages this job, a Manager or an Admin can record crew attendance.`}
          </Banner>
        </Screen>
      ) : (
        <CrewClock
          jobId={jobId}
          onlineOnly={allowed.crewPunchesOnlineOnly}
          managers={clientManagersToAsk(job.data?.data)}
        />
      )}
    </>
  );
}

function CrewClock({
  jobId,
  onlineOnly,
  managers,
}: {
  jobId: number;
  onlineOnly: boolean;
  managers: ClientManagerOption[];
}) {
  const queryClient = useQueryClient();
  const crew = useCrew(jobId);
  const punch = usePunch();
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState<string | null>(null);
  const [result, setResult] = useState<Result | null>(null);
  // M7: an online-only punch that failed to send is retried with the same event id.
  const [unsent, setUnsent] = useState<PunchPayload | null>(null);
  const [finishing, setFinishing] = useState(false);
  // Travel is asked at every clock-out, once for the group, before any lunch question.
  const [travelFor, setTravelFor] = useState<'clock_out' | 'finish' | null>(null);
  const [travel, setTravel] = useState<number | null>(null);
  // The Client Manager question: asked once for the whole group, before the clock-in.
  const [askingManager, setAskingManager] = useState(false);

  const members = crew.data?.data.crew ?? [];
  const picked = members.filter((m) => selected.has(m.employee.id));

  function resetClockOut() {
    setFinishing(false);
    setTravelFor(null);
    setTravel(null);
  }

  function toggle(employeeId: number) {
    setUnsent(null);
    resetClockOut();
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(employeeId)) next.delete(employeeId);
      else next.add(employeeId);
      return next;
    });
  }

  function selectWhere(predicate: (m: Member) => boolean) {
    setUnsent(null);
    setSelected(new Set(members.filter(predicate).map((m) => m.employee.id)));
  }

  async function send(payload: PunchPayload) {
    setResult(null);
    setBusy('Saving…');
    try {
      if (onlineOnly) {
        const outcome = await submitOnlineOnly(submitPunch, payload);
        if (outcome.kind === 'offline') {
          setUnsent(payload);
          setResult({
            kind: 'message',
            tone: 'danger',
            text: `Not sent: ${outcome.message} Group punches by Managers and Admins need a connection. Try again when online.`,
          });
          return;
        }
        setUnsent(null);
        setResult(resultFor(outcome));
      } else {
        const [outcome] = await punch([payload]);
        setResult(resultFor(outcome!));
      }
      setSelected(new Set());
      await queryClient.invalidateQueries({ queryKey: timekeepingKeys.crew(jobId) });
    } catch (error) {
      setResult({ kind: 'message', tone: 'danger', text: describeError(error) });
    } finally {
      setBusy(null);
    }
  }

  /**
   * ``travel`` (clock-out only) is the group's one travel answer; ``lunches``
   * (clock-out only) finishes each employee's workday with their own choice.
   */
  async function record(
    action: PunchPayload['action_type'],
    travelMinutes?: number,
    lunches?: Map<number, Lunch>,
    clientManagerId?: number | null,
  ) {
    const capturedAt = nowIso();
    setBusy('Getting your location…');
    const location = toLocationPayload(await capturePunchLocation());
    const ids = picked.map((m) => m.employee.id);
    await send(
      newPunch({
        action_type: action,
        job_id: jobId,
        captured_at: capturedAt,
        location,
        employee_ids: ids,
        // `null` is an explicit "Not sure"; undefined (no question) sends nothing.
        ...(action === 'clock_in' && clientManagerId !== undefined
          ? { client_manager_id: clientManagerId }
          : {}),
        ...(action === 'clock_out' && travelMinutes !== undefined
          ? { travel_minutes: travelMinutes }
          : {}),
        ...(onlineOnly && reason.trim() ? { reason: reason.trim() } : {}),
        ...(lunches
          ? {
              finish_workday: {
                employees: ids.map((id) => ({ employee_id: id, lunch: lunches.get(id)! })),
              },
            }
          : {}),
      }),
    );
    resetClockOut();
  }

  function answerTravel(minutes: number) {
    if (travelFor === 'finish') {
      setTravel(minutes);
      setTravelFor(null);
      setFinishing(true);
    } else {
      void record('clock_out', minutes);
    }
  }

  return (
    <Screen refreshing={crew.isRefetching} onRefresh={() => void crew.refetch()}>
      {onlineOnly ? null : <SyncStatus />}
      <CacheStatus cached={crew.data} />
      <QueryState
        isLoading={crew.isPending}
        error={crew.error && !crew.data ? describeError(crew.error) : null}
        empty={crew.isSuccess && members.length === 0}
        emptyText="No one is assigned to this job."
      />
      {members.length ? (
        <Card>
          <View style={styles.row}>
            <Button
              compact
              variant="secondary"
              label="Not clocked in"
              onPress={() => selectWhere((m) => !m.clocked_in)}
            />
            <Button
              compact
              variant="secondary"
              label="Clocked in here"
              onPress={() => selectWhere((m) => m.open_session?.job.id === jobId)}
            />
            <Button
              compact
              variant="secondary"
              label="None"
              onPress={() => selectWhere(() => false)}
            />
          </View>
          {members.map((member) => (
            <CrewRow
              key={member.employee.id}
              member={member}
              jobId={jobId}
              selected={selected.has(member.employee.id)}
              onToggle={() => toggle(member.employee.id)}
            />
          ))}
        </Card>
      ) : null}

      {onlineOnly ? (
        <>
          <TextField
            label="Reason (optional)"
            placeholder="e.g. Crew phone was dead"
            value={reason}
            onChangeText={(text) => {
              setUnsent(null);
              setReason(text);
            }}
            maxLength={500}
          />
          <Body muted>
            Office entries must be recorded within 15 minutes of the time they happen. Your location
            is stored but not checked against the site.
          </Body>
        </>
      ) : null}

      {busy ? <Body muted>{busy}</Body> : null}
      {unsent ? (
        <Button
          label="Try again"
          testID="crew-retry"
          busy={Boolean(busy)}
          onPress={() => void send(unsent)}
        />
      ) : (
        <>
          <Button
            label={`Clock in selected (${picked.length})`}
            testID="crew-clock-in"
            disabled={picked.length === 0}
            busy={Boolean(busy)}
            onPress={() => (managers.length > 0 ? setAskingManager(true) : void record('clock_in'))}
          />
          {askingManager ? (
            <ClientManagerQuestion
              managers={managers}
              prompt={`Which Client Manager is this for? One answer for the ${countOf(
                picked.length,
                'person',
                'people',
              )} selected.`}
              busy={Boolean(busy)}
              onAnswer={(id) => {
                setAskingManager(false);
                void record('clock_in', undefined, undefined, id);
              }}
              onCancel={() => setAskingManager(false)}
            />
          ) : null}
          <Button
            label={`Clock out of this job (${picked.length})`}
            variant="secondary"
            testID="crew-clock-out"
            disabled={picked.length === 0 || finishing || travelFor !== null}
            busy={Boolean(busy)}
            onPress={() => setTravelFor('clock_out')}
          />
          {travelFor !== null ? (
            <TravelQuestion
              prompt={`How long did the travel to this site take? One answer for the ${countOf(
                picked.length,
                'person',
                'people',
              )} selected.`}
              busy={Boolean(busy)}
              onAnswer={answerTravel}
              onCancel={resetClockOut}
            />
          ) : finishing && travel !== null ? (
            <FinishWorkdayPanel
              members={picked}
              busy={Boolean(busy)}
              onCancel={resetClockOut}
              onConfirm={(lunches) => void record('clock_out', travel, lunches)}
            />
          ) : (
            <Button
              label={`Finish workday (${picked.length})`}
              variant="danger"
              testID="crew-finish-workday"
              disabled={picked.length === 0}
              busy={Boolean(busy)}
              onPress={() => setTravelFor('finish')}
            />
          )}
          <Body muted>
            Clock out of this job when the crew moves to another job: their workday stays open.
            Finish workday when they are done for the day; you will choose each person&apos;s lunch.
            Every clock-out asks how long the travel to this site took.
          </Body>
        </>
      )}

      {result?.kind === 'message' ? (
        <Banner tone={result.tone} testID="crew-result">
          {result.text}
        </Banner>
      ) : null}
      {result?.kind === 'batch' ? <BatchResults batch={result.batch} /> : null}
    </Screen>
  );
}

/**
 * One explicit lunch choice per employee: nothing is preselected, and the
 * bulk buttons only fill in the individual choices.
 */
export function FinishWorkdayPanel({
  members,
  busy,
  onCancel,
  onConfirm,
}: {
  members: Member[];
  busy: boolean;
  onCancel: () => void;
  onConfirm: (lunches: Map<number, Lunch>) => void;
}) {
  const [lunches, setLunches] = useState<Map<number, Lunch>>(new Map());
  const setAll = (lunch: Lunch) => setLunches(new Map(members.map((m) => [m.employee.id, lunch])));
  const choose = (employeeId: number, lunch: Lunch) =>
    setLunches((current) => new Map(current).set(employeeId, lunch));
  const complete = members.every((m) => lunches.has(m.employee.id));

  return (
    <Card>
      <Heading>Finish workday</Heading>
      <Body>Was each person&apos;s lunch paid or unpaid?</Body>
      <View style={styles.row}>
        <Button compact variant="secondary" label="All paid" onPress={() => setAll('paid')} />
        <Button compact variant="secondary" label="All unpaid" onPress={() => setAll('unpaid')} />
      </View>
      {members.map((member) => {
        const chosen = lunches.get(member.employee.id);
        return (
          <View key={member.employee.id} style={styles.lunchRow}>
            <Text style={[styles.name, styles.grow]}>{member.employee.name}</Text>
            {(['paid', 'unpaid'] as const).map((lunch) => (
              <Button
                key={lunch}
                compact
                testID={`lunch-${member.employee.id}-${lunch}`}
                variant={chosen === lunch ? 'primary' : 'secondary'}
                label={LUNCH_LABELS[lunch].replace(' lunch', '')}
                onPress={() => choose(member.employee.id, lunch)}
              />
            ))}
          </View>
        );
      })}
      <Button
        label={complete ? `Finish workday (${members.length})` : 'Choose a lunch for everyone'}
        variant="danger"
        testID="crew-finish-confirm"
        disabled={!complete}
        busy={busy}
        onPress={() => complete && onConfirm(lunches)}
      />
      <Button label="Cancel" variant="secondary" onPress={onCancel} />
    </Card>
  );
}

function resultFor(outcome: PunchOutcome): Result {
  switch (outcome.kind) {
    case 'accepted':
      return { kind: 'batch', batch: outcome.result };
    case 'rejected':
      return outcome.result
        ? { kind: 'batch', batch: outcome.result }
        : { kind: 'message', tone: 'danger', text: outcome.message };
    case 'queued':
      return {
        kind: 'message',
        tone: 'info',
        text: `Saved on this phone for ${countOf(outcome.payload.employee_ids?.length ?? 0, 'person', 'people')}. It will be sent automatically when you are back online. Each person's result then appears in History, On this phone.`,
      };
  }
}

function CrewRow({
  member,
  jobId,
  selected,
  onToggle,
}: {
  member: Member;
  jobId: number;
  selected: boolean;
  onToggle: () => void;
}) {
  const where = member.open_session
    ? member.open_session.job.id === jobId
      ? `Clocked in here since ${member.open_session.clock_in_at ? formatTime(member.open_session.clock_in_at) : '?'}`
      : `Clocked in at ${member.open_session.job.job_number}`
    : 'Not clocked in';
  return (
    <Pressable
      testID={`crew-${member.employee.id}`}
      accessibilityRole="checkbox"
      accessibilityState={{ checked: selected }}
      onPress={onToggle}
      style={styles.member}
    >
      <Text style={[styles.box, selected && styles.boxOn]}>{selected ? '✓' : ''}</Text>
      <View style={styles.memberText}>
        <Text style={styles.name}>
          {member.employee.name}
          {member.employee.has_account ? '' : ' (no app account)'}
        </Text>
        <Text style={styles.muted}>{where}</Text>
      </View>
    </Pressable>
  );
}

export function BatchResults({ batch }: { batch: BatchResult }) {
  const accepted = batch.results.filter((r) => r.status === 'accepted').length;
  return (
    <Card>
      <Heading>
        {batch.action_type === 'clock_in' ? 'Clock-in' : 'Clock-out'}: {accepted} of{' '}
        {batch.results.length} accepted
      </Heading>
      {batch.results.map((r) => (
        <Body key={r.employee.id}>
          {r.status === 'accepted' ? '✓' : '✕'} {r.employee.name}: {r.message}
          {r.workday ? ` Workday finished (${LUNCH_LABELS[r.workday.lunch].toLowerCase()}).` : ''}
        </Body>
      ))}
    </Card>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row', gap: 8, flexWrap: 'wrap' },
  grow: { flex: 1 },
  lunchRow: { flexDirection: 'row', alignItems: 'center', gap: 8, paddingVertical: 6 },
  member: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
    paddingVertical: 10,
    borderBottomWidth: StyleSheet.hairlineWidth,
    borderBottomColor: colors.border,
  },
  box: {
    width: 26,
    height: 26,
    borderRadius: 6,
    borderWidth: 2,
    borderColor: colors.primary,
    textAlign: 'center',
    color: '#fff',
    fontWeight: '700',
  },
  boxOn: { backgroundColor: colors.primary },
  memberText: { flex: 1, gap: 2 },
  name: { fontSize: 16, color: colors.text },
  muted: { fontSize: 14, color: colors.muted },
});
