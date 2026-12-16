import { Body, Card, Heading, StatusBadge } from '@/components/ui';
import { formatDateTime } from '@/lib/company-time';

import { SessionCorrections } from '@/features/corrections/components/session-corrections';
import { formatTorontoTime } from '@/features/corrections/time-input';

import { LUNCH_LABELS } from '../punch-events';
import { effectiveClockIn, effectiveClockOut, timesCorrected, type Session } from '../schemas';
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

/** The day's lunch: what applies, what was recorded, and a pending change request. */
function LunchCard({ session }: { session: Session }) {
  const day = session.workday;
  const recorded = day?.recorded_lunch ?? null;
  return (
    <Card testID="lunch-card">
      <Heading>Lunch for this day</Heading>
      <Body testID="lunch-current">
        {day
          ? `${LUNCH_LABELS[day.lunch]}${
              day.lunch_was_corrected && recorded
                ? ` (corrected; recorded as ${LUNCH_LABELS[recorded].toLowerCase()})`
                : ''
            }`
          : 'No lunch recorded (the day was not finished)'}
      </Body>
      {session.lunch_corrected && day ? (
        <Body muted testID="lunch-corrected-line">
          {recorded
            ? `Lunch corrected to ${LUNCH_LABELS[day.lunch].toLowerCase()} (was ${LUNCH_LABELS[recorded].toLowerCase()})`
            : `Lunch set to ${LUNCH_LABELS[day.lunch].toLowerCase()} by a correction (none was recorded)`}
        </Body>
      ) : null}
      {session.lunch_correction_pending ? (
        <Body muted testID="lunch-pending">
          A lunch change for this day is waiting for a decision.
        </Body>
      ) : null}
    </Card>
  );
}

/** "Client Manager corrected to Will Moodie (was Brad George)", from the latest approved one. */
function correctedManagerLine(session: Session): string {
  const approved = (session.corrections ?? []).find(
    (c) => c.kind === 'client_manager' && c.status === 'approved',
  );
  const now = session.client_manager?.name ?? approved?.requested_client_manager?.name ?? '?';
  const was = approved?.original_client_manager?.name;
  return was
    ? `Client Manager corrected to ${now} (was ${was})`
    : `Client Manager set to ${now} by a correction (none was chosen)`;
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
        {timesCorrected(session) ? (
          <StatusBadge label="Corrected" tone="info" testID="session-corrected" />
        ) : null}
        {corrected.map((line) => (
          <Body key={line} muted testID="session-corrected-line">
            {line}
          </Body>
        ))}
        {session.lunch_corrected ? (
          <StatusBadge label="Lunch corrected" tone="info" testID="lunch-corrected" />
        ) : null}
        {session.client_manager ? (
          <Body testID="session-client-manager">Client Manager: {session.client_manager.name}</Body>
        ) : null}
        {session.client_manager_corrected ? (
          <>
            <StatusBadge
              label="Client Manager corrected"
              tone="info"
              testID="client-manager-corrected"
            />
            <Body muted testID="client-manager-corrected-line">
              {correctedManagerLine(session)}
            </Body>
          </>
        ) : null}
        {session.client_manager_correction_pending ? (
          <Body muted testID="client-manager-pending">
            A Client Manager change for this session is waiting for a decision.
          </Body>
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
      <LunchCard session={session} />
      <SessionCorrections corrections={session.corrections ?? []} allowWithdraw={allowWithdraw} />
      <PunchDetails title="Clock in (as recorded)" punch={session.clock_in} />
      <PunchDetails title="Clock out (as recorded)" punch={session.clock_out} />
    </>
  );
}
