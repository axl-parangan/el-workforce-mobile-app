import { render, screen } from '@testing-library/react-native';

import type { Session } from '../schemas';
import { sessionSchema } from '../schemas';
import { SessionDetails } from './session-details';
import { sessionTimes } from './session-row';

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
