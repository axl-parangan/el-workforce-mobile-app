import { useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';

import {
  Body,
  Card,
  colors,
  EmptyState,
  Heading,
  KeyValue,
  ListCard,
  ListRow,
  SectionHeader,
  StatusBadge,
} from '@/components/ui';

import { hoursFromSeconds, money, paidHours } from '../format';
import {
  WARNING_LABELS,
  type EmployeeSummary,
  type Exclusion,
  type PayrollPreview,
} from '../schemas';

/**
 * Totals, per-employee rows that expand to jobs and days, review warnings and
 * (drafts and previews only) the employee-days held back.
 */
export function PayrollSummary({ summary }: { summary: PayrollPreview }) {
  const { totals } = summary;
  return (
    <>
      <Card testID="payroll-totals">
        <Heading>Totals</Heading>
        <KeyValue label="Payable hours" value={paidHours(totals.hours_paid)} testID="total-hours" />
        <KeyValue label="Final pay" value={money(totals.final_amount)} testID="total-final" />
        <Body muted>
          Worked {hoursFromSeconds(totals.elapsed_seconds)} · lunch deducted{' '}
          {hoursFromSeconds(totals.lunch_deduction_seconds)} · travel{' '}
          {hoursFromSeconds(totals.travel_seconds)}
        </Body>
        <Body muted>
          Gross {money(totals.gross_pay)} · adjustments {money(totals.adjustment_amount)}
        </Body>
      </Card>

      <SectionHeader>Employees</SectionHeader>
      {summary.employees.length === 0 ? (
        <EmptyState
          testID="payroll-no-employees"
          title="Nothing to pay"
          message="No eligible attendance for this period."
        />
      ) : (
        <ListCard>
          {summary.employees.map((employee) => (
            <EmployeeRow key={employee.employee_id} employee={employee} />
          ))}
        </ListCard>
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
        subtitle={`${paidHours(employee.hours_paid)} · ${employee.hourly_rates
          .map((rate) => `$${rate}/h`)
          .join(', ')}`}
        right={<Text style={styles.amount}>{money(employee.final_amount)}</Text>}
        onPress={() => setOpen((value) => !value)}
      />
      {open ? (
        <View style={styles.detail} testID={`payroll-employee-${employee.employee_id}-detail`}>
          <Text style={styles.detailHeading}>By job</Text>
          {employee.jobs.map((job) => (
            <Text key={job.job_id} style={styles.detailLine}>
              {job.job_number}
              {job.client_name ? ` · ${job.client_name}` : ''} — {paidHours(job.hours_paid)} ·{' '}
              {money(job.final_amount)}
            </Text>
          ))}
          <Text style={styles.detailHeading}>By day</Text>
          {employee.days.map((day) => (
            <View key={day.work_date} style={styles.dayRow}>
              <Text style={styles.detailLine}>
                {day.work_date} — worked {hoursFromSeconds(day.elapsed_seconds)}, lunch{' '}
                {hoursFromSeconds(day.lunch_deduction_seconds)}, travel{' '}
                {hoursFromSeconds(day.travel_seconds)} → {paidHours(day.hours_paid)} ·{' '}
                {money(day.final_amount)}
              </Text>
              {day.is_prior_period ? <StatusBadge label="Earlier period" tone="info" /> : null}
              {day.warnings.map((w) => (
                <StatusBadge key={w} label={WARNING_LABELS[w] ?? w} tone="warning" />
              ))}
            </View>
          ))}
        </View>
      ) : null}
    </>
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
});
