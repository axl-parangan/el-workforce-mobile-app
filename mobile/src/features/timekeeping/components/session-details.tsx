import { Body, Card, Heading, StatusBadge } from '@/components/ui';
import { formatDateTime } from '@/lib/company-time';

import { SessionCorrections } from '@/features/corrections/components/session-corrections';
import { formatTorontoTime } from '@/features/corrections/time-input';

import { effectiveClockIn, effectiveClockOut, type Session } from '../schemas';
import { formatTravel } from '../travel';
import { REVIEW_LABELS, sessionTimes } from './session-row';

const SOURCE_LABELS: Record<string, string> = {
  mobile_online: 'phone (online)',
  mobile_offline_sync: 'phone (sent later)',
  admin_entry: 'office entry',
};

type Punch = NonNullable<Session['clock_in']>;

function PunchDetails({ title, punch }: { title: string; punch: Punch | null }) {
  if (!punch) {
    return (
      <Card>
        <Heading>{title}</Heading>
        <Body muted>Not recorded yet.</Body>
      </Card>
    );
  }
  const flags = punch.location.flags.join(', ');
  return (
    <Card>
      <Heading>{title}</Heading>
      <Body>{formatDateTime(punch.at)}</Body>
      <Body muted>
        Recorded from {SOURCE_LABELS[punch.source] ?? punch.source}
        {punch.performed_by ? ` by ${punch.performed_by.email}` : ''}. Received{' '}
        {formatDateTime(punch.received_at)}.
      </Body>
      <Body muted>
        Location: {punch.location.status.replace(/_/g, ' ')}
        {punch.location.distance_meters ? ` · ${punch.location.distance_meters} m from site` : ''}
        {flags ? ` · ${flags.replace(/_/g, ' ')}` : ''}
      </Body>
    </Card>
  );
}

/** "Clock-in corrected to Nov 24, 07:00 (was 08:00)": the effective time and the original. */
function correctedLines(session: Session): string[] {
  const lines: string[] = [];
  for (const [label, effective, punch] of [
    ['Clock-in', effectiveClockIn(session), session.clock_in?.at],
    ['Clock-out', effectiveClockOut(session), session.clock_out?.at],
  ] as const) {
    if (effective && punch && Date.parse(effective) !== Date.parse(punch)) {
      lines.push(
        `${label} corrected to ${formatTorontoTime(effective)} (was ${formatTorontoTime(punch)})`,
      );
    } else if (effective && !punch && label === 'Clock-out') {
      lines.push(
        `${label} set by a correction: ${formatTorontoTime(effective)} (no punch recorded)`,
      );
    }
  }
  return lines;
}

export function SessionDetails({
  session,
  allowWithdraw = false,
}: {
  session: Session;
  allowWithdraw?: boolean;
}) {
  const corrected = correctedLines(session);
  return (
    <>
      <Card>
        <Heading>
          {session.job.job_number} · {session.job.name}
        </Heading>
        <Body>{session.employee.name}</Body>
        <Body muted>{sessionTimes(session)}</Body>
        {corrected.length ? (
          <>
            <StatusBadge label="Corrected" tone="info" testID="session-corrected" />
            {corrected.map((line) => (
              <Body key={line} muted testID="session-corrected-line">
                {line}
              </Body>
            ))}
          </>
        ) : null}
        <Body>
          {session.session_status === 'open' ? 'Open' : 'Closed'} ·{' '}
          {REVIEW_LABELS[session.review_status] ?? session.review_status}
        </Body>
        {session.session_status === 'closed' ? (
          <Body testID="session-travel">
            Travel:{' '}
            {typeof session.travel_minutes === 'number'
              ? formatTravel(session.travel_minutes)
              : 'not answered'}
          </Body>
        ) : null}
        {session.exception_flags.length ? (
          <Body muted>Flags: {session.exception_flags.join(', ').replace(/_/g, ' ')}</Body>
        ) : null}
      </Card>
      <SessionCorrections corrections={session.corrections ?? []} allowWithdraw={allowWithdraw} />
      <PunchDetails title="Clock in (as recorded)" punch={session.clock_in} />
      <PunchDetails title="Clock out (as recorded)" punch={session.clock_out} />
    </>
  );
}
