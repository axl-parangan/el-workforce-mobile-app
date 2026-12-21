import { useRouter } from 'expo-router';
import { useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import {
  Body,
  Button,
  Card,
  colors,
  EmptyState,
  Heading,
  KeyValue,
  ListCard,
  ListRow,
  SectionHeader,
  Segmented,
  StatusBadge,
} from '@/components/ui';
import { useRolePath } from '@/features/auth/capabilities';
import { formatTime } from '@/lib/company-time';

import { hoursAndMoney, hoursFromSeconds, money, paidHours } from '../format';
import { SignOffControls } from './signoff-controls';
import {
  WARNING_LABELS,
  type DaySession,
  type EmployeeSummary,
  type Exclusion,
  type JobGroup,
  type PayrollPreview,
} from '../schemas';

type View_ = 'employee' | 'job';

/** One job group: its job and Client Manager (null: "No Client Manager"). */
export type GroupFocus = { jobId: number; managerId: number | null; nonce: number };

/**
 * Totals, per-employee rows that expand to jobs and days, review warnings and
 * (drafts and previews only) the employee-days held back.
 */
export function PayrollSummary({
  summary,
  focus = null,
}: {
  summary: PayrollPreview;
  /** A job group to show in the By job view, opened (the shortcut from the approval gate). */
  focus?: GroupFocus | null;
}) {
  const { totals } = summary;
  // A focus (the shortcut from the approval gate) opens the By job view; the user's own choice
  // wins again once they pick a view after it.
  const focusNonce = focus?.nonce ?? -1;
  const [choice, setChoice] = useState<{ view: View_; nonce: number }>({
    view: 'employee',
    nonce: -1,
  });
  const view: View_ = choice.nonce === focusNonce ? choice.view : focus ? 'job' : choice.view;
  const setView = (next: View_) => setChoice({ view: next, nonce: focusNonce });
  const status = (summary as { status?: string }).status;
  const locked = status === 'approved' || status === 'paid';
  return (
    <>
      <Card testID="payroll-totals">
        <Heading>Totals</Heading>
        <KeyValue label="Payable hours" value={paidHours(totals.hours_paid)} testID="total-hours" />
        {totals.final_amount !== undefined ? (
          <KeyValue label="Final pay" value={money(totals.final_amount)} testID="total-final" />
        ) : null}
        <Body muted>
          Worked {hoursFromSeconds(totals.elapsed_seconds)} · lunch deducted{' '}
          {hoursFromSeconds(totals.lunch_deduction_seconds)} · travel{' '}
          {hoursFromSeconds(totals.travel_seconds)}
        </Body>
        {totals.gross_pay !== undefined && totals.adjustment_amount !== undefined ? (
          <Body muted>
            Gross {money(totals.gross_pay)} · adjustments {money(totals.adjustment_amount)}
          </Body>
        ) : null}
      </Card>

      <Segmented<View_>
        value={view}
        onChange={setView}
        options={[
          { value: 'employee', label: 'By employee' },
          { value: 'job', label: 'By job' },
        ]}
      />

      {summary.employees.length === 0 ? (
        <>
          <SectionHeader>{view === 'job' ? 'Jobs' : 'Employees'}</SectionHeader>
          <EmptyState
            testID="payroll-no-employees"
            title="Nothing to pay"
            message="No eligible attendance for this period."
          />
        </>
      ) : view === 'employee' ? (
        <>
          <SectionHeader>Employees</SectionHeader>
          <ListCard>
            {summary.employees.map((employee) => (
              <EmployeeRow key={employee.employee_id} employee={employee} />
            ))}
          </ListCard>
        </>
      ) : (
        <JobView
          jobs={summary.jobs}
          periodStart={summary.period_start}
          locked={locked}
          focus={focus}
        />
      )}

      {summary.warnings.length ? (
        <>
          <SectionHeader>Warnings</SectionHeader>
          <ListCard testID="payroll-warnings">
            {summary.warnings.map((entry) => (
              <ListRow
                key={`${entry.employee_id}-${entry.work_date}`}
                title={`${entry.employee_name} · ${entry.work_date}`}
                subtitle={entry.warnings.map((w) => WARNING_LABELS[w] ?? w).join(' · ')}
              />
            ))}
          </ListCard>
          <Body muted>Warnings are for review only; they never change pay.</Body>
        </>
      ) : null}

      {summary.excluded !== undefined ? <Exclusions exclusions={summary.excluded} /> : null}
    </>
  );
}

function EmployeeRow({ employee }: { employee: EmployeeSummary }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <ListRow
        testID={`payroll-employee-${employee.employee_id}`}
        title={employee.employee_name}
        subtitle={
          employee.hourly_rates
            ? `${paidHours(employee.hours_paid)} · ${employee.hourly_rates
                .map((rate) => `$${rate}/h`)
                .join(', ')}`
            : paidHours(employee.hours_paid)
        }
        right={
          employee.final_amount !== undefined ? (
            <Text style={styles.amount}>{money(employee.final_amount)}</Text>
          ) : undefined
        }
        onPress={() => setOpen((value) => !value)}
      />
      {open ? (
        <View style={styles.detail} testID={`payroll-employee-${employee.employee_id}-detail`}>
          <Text style={styles.detailHeading}>By job</Text>
          {employee.jobs.map((job) => (
            <Text key={job.job_id} style={styles.detailLine}>
              {job.job_number}
              {job.client_name ? ` · ${job.client_name}` : ''} —{' '}
              {hoursAndMoney(job.hours_paid, job.final_amount)}
            </Text>
          ))}
          <Text style={styles.detailHeading}>By day</Text>
          {employee.days.map((day) => (
            <DayRow
              key={day.work_date}
              testID={`day-${employee.employee_id}-${day.work_date}`}
              day={day}
              warnings={day.warnings}
            />
          ))}
        </View>
      ) : null}
    </>
  );
}

type DayLike = {
  work_date: string;
  is_prior_period: boolean;
  elapsed_seconds: number;
  lunch_deduction_seconds: number;
  travel_seconds: number;
  hours_paid: string;
  final_amount?: string;
  sessions: DaySession[];
};

/** A day's figures; tap it to see its sessions (start to finish, job, travel, lunch). */
function DayRow({
  day,
  warnings = [],
  testID,
}: {
  day: DayLike;
  warnings?: string[];
  testID: string;
}) {
  const [open, setOpen] = useState(false);
  return (
    <View style={styles.dayRow}>
      <Pressable
        testID={testID}
        accessibilityRole="button"
        accessibilityState={{ expanded: open }}
        onPress={() => setOpen((value) => !value)}
      >
        <Text style={styles.detailLine}>
          {day.work_date} — worked {hoursFromSeconds(day.elapsed_seconds)}, lunch{' '}
          {hoursFromSeconds(day.lunch_deduction_seconds)}, travel{' '}
          {hoursFromSeconds(day.travel_seconds)} → {hoursAndMoney(day.hours_paid, day.final_amount)}
        </Text>
      </Pressable>
      {day.is_prior_period ? <StatusBadge label="Earlier period" tone="info" /> : null}
      {warnings.map((w) => (
        <StatusBadge key={w} label={WARNING_LABELS[w] ?? w} tone="warning" />
      ))}
      {open ? (
        <View style={styles.sessions} testID={`${testID}-sessions`}>
          {day.sessions.length === 0 ? (
            <Text style={styles.detailLine}>No session details from this server.</Text>
          ) : (
            day.sessions.map((session) => (
              <SessionLine key={session.session_id} session={session} />
            ))
          )}
        </View>
      ) : null}
    </View>
  );
}

/** One session: start to finish (company time), job, travel and lunch, with a link to it. */
function SessionLine({ session }: { session: DaySession }) {
  const router = useRouter();
  const to = useRolePath();
  const start = session.clock_in ? formatTime(session.clock_in) : '?';
  const end = session.clock_out ? formatTime(session.clock_out) : '?';
  return (
    <View style={styles.session} testID={`payroll-session-${session.session_id}`}>
      <Text style={styles.detailLine}>
        {start}–{end} · {session.job_number}
        {session.client_name ? ` · ${session.client_name}` : ''}
      </Text>
      <Text style={styles.sessionMeta}>
        Travel {hoursFromSeconds(session.travel_seconds)} · lunch{' '}
        {hoursFromSeconds(session.lunch_deduction_seconds)} → {paidHours(session.hours_paid)}
      </Text>
      {session.corrected ? (
        <StatusBadge
          label="Corrected"
          tone="info"
          testID={`session-${session.session_id}-corrected`}
        />
      ) : null}
      <Button
        compact
        variant="secondary"
        label="Open session"
        testID={`open-session-${session.session_id}`}
        onPress={() => router.push(to(`/attendance/${session.session_id}`))}
      />
    </View>
  );
}

/** Client → job rows (hours and pay), which expand to employees and then days. */
function JobView({
  jobs,
  periodStart,
  locked,
  focus,
}: {
  jobs: JobGroup[];
  periodStart: string;
  locked: boolean;
  focus: GroupFocus | null;
}) {
  if (jobs.length === 0) {
    return (
      <Body muted testID="payroll-no-jobs">
        This server does not send the job view yet.
      </Body>
    );
  }
  const clients = [...new Set(jobs.map((job) => job.client_name))];
  return (
    <>
      {clients.map((client) => {
        const ofClient = jobs.filter((job) => job.client_name === client);
        // Client → Client Manager → Job. Clients that do not use Client Managers show their jobs
        // directly; for the others a missing manager is its own "No Client Manager" group.
        const grouped = ofClient.some(
          (job) => job.client_manager !== null || job.client_uses_client_managers,
        );
        const managerIds = [
          ...new Set(
            [...ofClient]
              .sort((a, b) => Number(a.client_manager === null) - Number(b.client_manager === null))
              .map((job) => job.client_manager?.id ?? null),
          ),
        ];
        return (
          <View key={client || 'no-client'} testID={`client-${client || 'none'}`}>
            <SectionHeader>{client || 'No client'}</SectionHeader>
            {grouped ? (
              managerIds.map((managerId) => {
                const rows = ofClient.filter(
                  (job) => (job.client_manager?.id ?? null) === managerId,
                );
                const name = rows[0]?.client_manager?.name;
                return (
                  <View
                    key={managerId ?? 'none'}
                    testID={`manager-${client || 'none'}-${managerId ?? 'none'}`}
                  >
                    <Heading>{name ?? 'No Client Manager'}</Heading>
                    {managerId === null ? (
                      <Body muted testID="no-client-manager-hint">
                        No Client Manager was chosen for this time. Fix it with a correction on the
                        session before invoicing.
                      </Body>
                    ) : null}
                    <ListCard>
                      {rows.map((job) => (
                        <JobRow
                          key={`${job.job_id}-${managerId ?? 'none'}`}
                          job={job}
                          periodStart={periodStart}
                          locked={locked}
                          focus={focus}
                        />
                      ))}
                    </ListCard>
                  </View>
                );
              })
            ) : (
              <ListCard>
                {ofClient.map((job) => (
                  <JobRow
                    key={`${job.job_id}-none`}
                    job={job}
                    periodStart={periodStart}
                    locked={locked}
                    focus={focus}
                  />
                ))}
              </ListCard>
            )}
          </View>
        );
      })}
    </>
  );
}

function JobRow({
  job,
  periodStart,
  locked,
  focus,
}: {
  job: JobGroup;
  periodStart: string;
  locked: boolean;
  focus: GroupFocus | null;
}) {
  const [manual, setManual] = useState<{ open: boolean; nonce: number } | null>(null);
  const focused =
    focus !== null &&
    focus.jobId === job.job_id &&
    focus.managerId === (job.client_manager?.id ?? null);
  const nonce = focus?.nonce ?? -1;
  const open = manual && manual.nonce === nonce ? manual.open : focused;
  const setOpen = (update: (value: boolean) => boolean) => setManual({ open: update(open), nonce });
  return (
    <>
      <ListRow
        testID={`job-${job.job_id}`}
        title={job.job_number}
        subtitle={`${paidHours(job.hours_paid)} · worked ${hoursFromSeconds(job.elapsed_seconds)}`}
        right={
          job.final_amount !== undefined ? (
            <Text style={styles.amount}>{money(job.final_amount)}</Text>
          ) : undefined
        }
        onPress={() => setOpen((value) => !value)}
      />
      <SignOffControls job={job} periodStart={periodStart} locked={locked} />
      {open ? (
        <View style={styles.detail} testID={`job-${job.job_id}-detail`}>
          {job.employees.map((employee) => (
            <JobEmployee key={employee.employee_id} job={job} employee={employee} />
          ))}
        </View>
      ) : null}
    </>
  );
}

function JobEmployee({
  job,
  employee,
}: {
  job: JobGroup;
  employee: JobGroup['employees'][number];
}) {
  const [open, setOpen] = useState(false);
  return (
    <View style={styles.dayRow}>
      <Pressable
        testID={`job-${job.job_id}-employee-${employee.employee_id}`}
        accessibilityRole="button"
        accessibilityState={{ expanded: open }}
        onPress={() => setOpen((value) => !value)}
      >
        <Text style={styles.detailHeading}>
          {employee.employee_name} — {hoursAndMoney(employee.hours_paid, employee.final_amount)}
        </Text>
      </Pressable>
      {open
        ? employee.days.map((day) => (
            <DayRow
              key={day.work_date}
              testID={`jobday-${job.job_id}-${employee.employee_id}-${day.work_date}`}
              day={day}
              warnings={day.warnings}
            />
          ))
        : null}
    </View>
  );
}

function Exclusions({ exclusions }: { exclusions: Exclusion[] }) {
  return (
    <>
      <SectionHeader>Held back</SectionHeader>
      {exclusions.length === 0 ? (
        <Body muted testID="payroll-no-exclusions">
          Nothing is held back.
        </Body>
      ) : (
        <ListCard testID="payroll-exclusions">
          {exclusions.map((e) => (
            <ListRow
              key={`${e.employee_id}-${e.work_date}`}
              title={`${e.employee_name} · ${e.work_date}`}
              subtitle={[...e.reason_labels, ...e.incomplete_labels].join(' · ')}
            />
          ))}
        </ListCard>
      )}
      <Body muted>
        Held-back days are paid by a later run once they are complete or have a rate.
      </Body>
    </>
  );
}

const styles = StyleSheet.create({
  amount: { color: colors.text, fontWeight: '700' },
  detail: { paddingHorizontal: 16, paddingBottom: 12, gap: 4 },
  detailHeading: { color: colors.muted, fontWeight: '700', marginTop: 6 },
  detailLine: { color: colors.text },
  dayRow: { gap: 4 },
  sessions: { gap: 8, paddingLeft: 12, paddingVertical: 4 },
  session: { gap: 4 },
  sessionMeta: { color: colors.muted },
});
