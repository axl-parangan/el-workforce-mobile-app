import { ListRow, StatusBadge } from '@/components/ui';
import { formatDuration, formatTime } from '@/lib/company-time';

import { effectiveClockIn, effectiveClockOut, timesCorrected, type Session } from '../schemas';

export const REVIEW_LABELS: Record<string, string> = {
  not_required: 'No review needed',
  pending: 'Needs review',
  approved: 'Approved',
  rejected: 'Rejected',
};

/** Effective times (an approved correction overrides the punch), with "corrected" when so. */
export function sessionTimes(session: Session): string {
  const clockIn = effectiveClockIn(session);
  const clockOut = effectiveClockOut(session);
  const start = clockIn ? formatTime(clockIn) : '?';
  const end = clockOut ? formatTime(clockOut) : 'now';
  const duration =
    session.duration_seconds !== null ? ` · ${formatDuration(session.duration_seconds)}` : '';
  return `${session.work_date} · ${start}–${end}${duration}${timesCorrected(session) ? ' · corrected' : ''}${
    session.lunch_corrected ? ' · lunch corrected' : ''
  }`;
}

export function SessionRow({
  session,
  onPress,
  showEmployee = false,
}: {
  session: Session;
  onPress: () => void;
  showEmployee?: boolean;
}) {
  const hasFlags = session.exception_flags.length > 0;
  const flagged =
    session.review_status === 'pending' || session.review_status === 'rejected' || hasFlags;
  const label =
    session.session_status === 'open'
      ? 'Open'
      : session.review_status === 'not_required' && hasFlags
        ? 'Flagged'
        : (REVIEW_LABELS[session.review_status] ?? session.review_status);
  const title = showEmployee
    ? `${session.employee.name} · ${session.job.job_number}`
    : `${session.job.job_number} · ${session.job.name}`;
  return (
    <ListRow
      testID={`session-${session.id}`}
      title={title}
      subtitle={sessionTimes(session)}
      onPress={onPress}
      chevron
      right={
        <StatusBadge
          label={label}
          tone={session.session_status === 'open' ? 'info' : flagged ? 'warning' : 'neutral'}
        />
      }
    />
  );
}
