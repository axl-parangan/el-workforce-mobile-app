import { StyleSheet, View } from 'react-native';

import { Body, Card, Heading, StatusBadge } from '@/components/ui';
import { formatTime } from '@/lib/company-time';
import { spacing } from '@/theme/tokens';

import type { InvoiceJob, InvoiceLine } from '../schemas';

function times(line: InvoiceLine): string {
  if (!line.start && !line.finish) return '—';
  return `${line.start ? formatTime(line.start) : '?'}–${line.finish ? formatTime(line.finish) : '?'}`;
}

/** One session: date, employee, start and finish, then the server's hours. Never summed here. */
export function LineRow({ line }: { line: InvoiceLine }) {
  return (
    <View style={styles.line} testID={`line-${line.session_id}`}>
      <Body>
        {line.work_date} · {line.employee_name} · {times(line)}
      </Body>
      <Body muted testID={`line-hours-${line.session_id}`}>
        Work {line.work_hours} h · Travel {line.travel_hours} h · Total {line.total_hours} h · Lunch
        deducted {line.lunch_deducted_hours} h
      </Body>
      {line.corrected || line.prior_period ? (
        <View style={styles.badges}>
          {line.corrected ? (
            <StatusBadge label="Corrected" tone="info" testID={`corrected-${line.session_id}`} />
          ) : null}
          {line.prior_period ? (
            <StatusBadge
              label="Prior period"
              tone="warning"
              testID={`prior-period-${line.session_id}`}
            />
          ) : null}
        </View>
      ) : null}
    </View>
  );
}

/** A job: its subtotal (from the server) and its lines, already sorted by the server. */
export function JobSection({ job }: { job: InvoiceJob }) {
  return (
    <Card testID={`job-${job.job_id}`}>
      <Heading>{job.job_number}</Heading>
      <Body testID={`job-total-${job.job_id}`}>
        Subtotal: Work {job.totals.work_hours} h · Travel {job.totals.travel_hours} h · Total{' '}
        {job.totals.total_hours} h
      </Body>
      {job.lines.map((line) => (
        <LineRow key={line.session_id} line={line} />
      ))}
    </Card>
  );
}

const styles = StyleSheet.create({
  line: { gap: 4, paddingVertical: spacing.sm },
  badges: { flexDirection: 'row', gap: spacing.sm, flexWrap: 'wrap' },
});
