import { render, screen } from '@testing-library/react-native';

import type { Session } from '../schemas';
import { sessionSchema } from '../schemas';
import { SessionDetails } from './session-details';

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
