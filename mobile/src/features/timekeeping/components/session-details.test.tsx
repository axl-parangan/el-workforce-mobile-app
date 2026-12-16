import { screen } from '@testing-library/react-native';

import { renderWithQuery as render } from '@/test-utils/render';

import type { Session } from '../schemas';
import { sessionSchema } from '../schemas';
import { SessionDetails } from './session-details';
import { sessionTimes } from './session-row';

jest.mock('@/features/auth/auth-provider', () => ({ useAuth: () => ({ user: null }) }));

const base = {
  id: 9,
  employee: { id: 5, name: 'Ana Crew' },
  job: { id: 1, job_number: 'J-1', name: 'Tower' },
  work_date: '2026-12-08',
  session_status: 'closed',
  review_status: 'not_required',
  exception_flags: [],
  clock_in: null,
  clock_out: null,
  duration_seconds: 3600,
  reviewed_by: null,
  reviewed_at: null,
  workday: null,
};

it('shows the travel answered at clock-out', async () => {
  await render(<SessionDetails session={sessionSchema.parse({ ...base, travel_minutes: 90 })} />);
  expect(screen.getByTestId('session-travel')).toHaveTextContent('Travel: 1 h 30');
});

it('says when travel was not answered, including sessions from older servers', async () => {
  const older = sessionSchema.parse(base); // no travel_minutes key at all
  expect(older.travel_minutes).toBeUndefined();
  await render(<SessionDetails session={older} />);
  expect(screen.getByTestId('session-travel')).toHaveTextContent('Travel: not answered');
});

it('shows no travel line for an open session', async () => {
  const open: Session = sessionSchema.parse({ ...base, session_status: 'open' });
  await render(<SessionDetails session={open} />);
  expect(screen.queryByTestId('session-travel')).toBeNull();
});

// --- Effective times (ADR 013) ----------------------------------------------------------

const punchAt = (at: string) => ({
  punch_id: 1,
  at,
  received_at: at,
  event_id: 'e',
  source: 'mobile_online',
  performed_by: null,
  location: {
    status: 'verified',
    flags: [],
    requires_review: false,
    latitude: null,
    longitude: null,
    accuracy_meters: null,
    distance_meters: null,
  },
});

const correctedSession = () =>
  sessionSchema.parse({
    ...base,
    work_date: '2026-11-24',
    clock_in: punchAt('2026-11-24T08:00:00-05:00'),
    clock_out: punchAt('2026-11-24T12:00:00-05:00'),
    effective_clock_in_at: '2026-11-24T07:00:00-05:00',
    effective_clock_out_at: '2026-11-24T12:30:00-05:00',
    corrected: true,
    duration_seconds: 19800,
  });

it('shows the effective times, marked corrected', async () => {
  expect(sessionTimes(correctedSession())).toBe('2026-11-24 · 07:00–12:30 · 5h 30m · corrected');
});

it('shows "Corrected" with the original time next to the corrected one', async () => {
  await render(<SessionDetails session={correctedSession()} />);

  expect(screen.getByTestId('session-corrected')).toHaveTextContent('Corrected');
  const lines = screen.getAllByTestId('session-corrected-line').map((l) => l.props.children);
  expect(lines.join('|')).toContain('Clock-in corrected to Nov 24, 07:00 (was Nov 24, 08:00)');
  expect(lines.join('|')).toContain('Clock-out corrected to Nov 24, 12:30 (was Nov 24, 12:00)');
});

it('labels the punches as recorded, so the original stays visible', async () => {
  await render(<SessionDetails session={correctedSession()} />);
  expect(screen.getByText('Clock in (as recorded)')).toBeTruthy();
  expect(screen.getByText('Clock out (as recorded)')).toBeTruthy();
});

it('shows a session closed by a correction, which has no clock-out punch', async () => {
  const closed = sessionSchema.parse({
    ...base,
    work_date: '2026-11-24',
    clock_in: punchAt('2026-11-24T08:00:00-05:00'),
    clock_out: null,
    effective_clock_in_at: '2026-11-24T08:00:00-05:00',
    effective_clock_out_at: '2026-11-24T16:00:00-05:00',
    corrected: true,
    duration_seconds: 28800,
    travel_minutes: 45,
  });
  await render(<SessionDetails session={closed} />);
  expect(screen.getByTestId('session-corrected-line')).toHaveTextContent(
    'Clock-out set by a correction: Nov 24, 16:00 (no punch recorded)',
  );
  expect(screen.getByTestId('session-travel')).toHaveTextContent('Travel: 45 min');
});

it('shows plain punch times for an uncorrected session and for older servers', async () => {
  const older = sessionSchema.parse({
    ...base,
    work_date: '2026-11-24',
    clock_in: punchAt('2026-11-24T08:00:00-05:00'),
    clock_out: punchAt('2026-11-24T12:00:00-05:00'),
    duration_seconds: 14400,
  }); // no effective_* fields at all
  expect(sessionTimes(older)).toBe('2026-11-24 · 08:00–12:00 · 4h 00m');
  await render(<SessionDetails session={older} />);
  expect(screen.queryByTestId('session-corrected')).toBeNull();
});

// --- C1: "Corrected" is about times, "Lunch corrected" about the day's lunch ---------------------

const DAY = {
  finished: true,
  lunch: 'unpaid',
  recorded_lunch: 'paid',
  lunch_was_corrected: true,
  finished_at: '2026-11-24T16:30:00-05:00',
  is_final_session: true,
  carries_lunch: true,
};

function flagged(extra: Record<string, unknown>) {
  return sessionSchema.parse({
    ...base,
    work_date: '2026-11-24',
    clock_in: punchAt('2026-11-24T08:00:00-05:00'),
    clock_out: punchAt('2026-11-24T12:00:00-05:00'),
    effective_clock_in_at: '2026-11-24T08:00:00-05:00',
    effective_clock_out_at: '2026-11-24T12:00:00-05:00',
    duration_seconds: 14400,
    ...extra,
  });
}

const TIME_CHANGE = {
  effective_clock_out_at: '2026-11-24T12:30:00-05:00',
  duration_seconds: 16200,
};

it('shows "Corrected (was …)" for a session whose times were corrected, and no lunch badge', async () => {
  const session = flagged({ corrected: true, times_corrected: true, ...TIME_CHANGE });
  await render(<SessionDetails session={session} />);

  expect(screen.getByTestId('session-corrected')).toHaveTextContent('Corrected');
  expect(screen.getByTestId('session-corrected-line')).toHaveTextContent(
    'Clock-out corrected to Nov 24, 12:30 (was Nov 24, 12:00)',
  );
  expect(screen.queryByTestId('lunch-corrected')).toBeNull();
  expect(sessionTimes(session)).toMatch(/ · corrected$/);
});

it('shows a "Lunch corrected" badge, with what it was, when only the lunch was corrected', async () => {
  const session = flagged({
    corrected: true,
    times_corrected: false,
    lunch_corrected: true,
    workday: DAY,
  });
  await render(<SessionDetails session={session} />);

  expect(screen.queryByTestId('session-corrected')).toBeNull();
  expect(screen.queryByTestId('session-corrected-line')).toBeNull();
  expect(screen.getByTestId('lunch-corrected')).toHaveTextContent('Lunch corrected');
  expect(screen.getByTestId('lunch-corrected-line')).toHaveTextContent(
    'Lunch corrected to unpaid lunch (was paid lunch)',
  );
  expect(screen.getByTestId('lunch-current')).toHaveTextContent(
    'Unpaid lunch (corrected; recorded as paid lunch)',
  );
  expect(sessionTimes(session)).toBe('2026-11-24 · 08:00–12:00 · 4h 00m · lunch corrected');
});

it('says so when the correction gave a lunch to a day that had none recorded', async () => {
  const session = flagged({
    corrected: true,
    lunch_corrected: true,
    workday: { ...DAY, finished: false, recorded_lunch: null, finished_at: null },
  });
  await render(<SessionDetails session={session} />);
  expect(screen.getByTestId('lunch-corrected-line')).toHaveTextContent(
    'Lunch set to unpaid lunch by a correction (none was recorded)',
  );
});

it('shows both badges for a session with both kinds of correction', async () => {
  const session = flagged({
    corrected: true,
    times_corrected: true,
    lunch_corrected: true,
    workday: DAY,
    ...TIME_CHANGE,
  });
  await render(<SessionDetails session={session} />);

  expect(screen.getByTestId('session-corrected')).toBeTruthy();
  expect(screen.getByTestId('lunch-corrected')).toBeTruthy();
  expect(sessionTimes(session)).toMatch(/ · corrected · lunch corrected$/);
});

it('shows neither badge for an uncorrected session, and an older server’s flag still counts', async () => {
  await render(<SessionDetails session={flagged({ corrected: false, times_corrected: false })} />);
  expect(screen.queryByTestId('session-corrected')).toBeNull();
  expect(screen.queryByTestId('lunch-corrected')).toBeNull();
});

it('treats a server without times_corrected as "corrected" meaning the times', async () => {
  await render(<SessionDetails session={flagged({ corrected: true, ...TIME_CHANGE })} />);
  expect(screen.getByTestId('session-corrected')).toBeTruthy();
  expect(screen.queryByTestId('lunch-corrected')).toBeNull();
});

it('shows the day’s lunch on every session of it, and a pending change request', async () => {
  const session = flagged({
    lunch_correction_pending: true,
    workday: { ...DAY, carries_lunch: false },
  });
  await render(<SessionDetails session={session} />);
  expect(screen.getByTestId('lunch-current')).toHaveTextContent(/Unpaid lunch/);
  expect(screen.getByTestId('lunch-pending')).toHaveTextContent(
    'A lunch change for this day is waiting for a decision.',
  );
  expect(screen.queryByTestId('lunch-corrected')).toBeNull(); // not the carrying session
});

it('says so when the day has no lunch (C4)', async () => {
  await render(<SessionDetails session={flagged({ workday: null })} />);
  expect(screen.getByTestId('lunch-current')).toHaveTextContent(
    'No lunch recorded (the day was not finished)',
  );
});

// --- Client Manager: its own badge, separate from the time and lunch badges ---------------------

const MANAGER_CHANGE = {
  client_manager: { id: 10, name: 'Will Moodie' },
  client_manager_corrected: true,
  corrections: [
    {
      id: 1,
      session_id: 1,
      kind: 'client_manager',
      status: 'approved',
      original_time: null,
      requested_time: null,
      original_client_manager: { id: 8, name: 'Brad George' },
      requested_client_manager: { id: 10, name: 'Will Moodie' },
      reason: 'x'.repeat(12),
      travel_minutes: null,
      requested_by: { id: 1, name: 'Ana' },
      decided_by: null,
      decided_at: null,
      decision_note: '',
      created_at: '2026-11-25T09:00:00-05:00',
      requested_after_seconds: 0,
    },
  ],
};

it('shows a separate "Client Manager corrected" badge, and says what it was', async () => {
  const session = flagged(MANAGER_CHANGE);
  await render(<SessionDetails session={session} />);

  expect(screen.getByTestId('session-client-manager')).toHaveTextContent(
    'Client Manager: Will Moodie',
  );
  expect(screen.getByTestId('client-manager-corrected')).toHaveTextContent(
    'Client Manager corrected',
  );
  expect(screen.getByTestId('client-manager-corrected-line')).toHaveTextContent(
    'Client Manager corrected to Will Moodie (was Brad George)',
  );
  expect(screen.queryByTestId('session-corrected')).toBeNull();
  expect(screen.queryByTestId('lunch-corrected')).toBeNull();
});

it('shows all three badges for a session with time, lunch and Client Manager corrections', async () => {
  const session = flagged({
    ...MANAGER_CHANGE,
    corrected: true,
    times_corrected: true,
    lunch_corrected: true,
    workday: DAY,
    ...TIME_CHANGE,
  });
  await render(<SessionDetails session={session} />);
  expect(screen.getByTestId('session-corrected')).toBeTruthy();
  expect(screen.getByTestId('lunch-corrected')).toBeTruthy();
  expect(screen.getByTestId('client-manager-corrected')).toBeTruthy();
});

it('shows no Client Manager badge for an uncorrected one, and a pending note for a request', async () => {
  await render(
    <SessionDetails
      session={flagged({
        client_manager: { id: 8, name: 'Brad George' },
        client_manager_correction_pending: true,
      })}
    />,
  );
  expect(screen.getByTestId('session-client-manager')).toHaveTextContent(
    'Client Manager: Brad George',
  );
  expect(screen.queryByTestId('client-manager-corrected')).toBeNull();
  expect(screen.getByTestId('client-manager-pending')).toBeTruthy();
});
