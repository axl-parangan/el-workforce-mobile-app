/**
 * Flags are informational (ADR 012): staff attendance opens on the Flagged
 * view (`flagged=true`); the Pending tab keeps sessions left pending review.
 */
import { fireEvent, screen, waitFor } from '@testing-library/react-native';

import type { CurrentUser } from '@/features/auth/schemas';
import type { StaffSession } from '@/features/timekeeping/schemas';
import { makeUser } from '@/test-utils/fixtures';
import { renderWithQuery as render } from '@/test-utils/render';

import { StaffAttendanceScreen } from './staff-attendance-screen';

let mockUser: CurrentUser;
const mockList = jest.fn();
const mockRequest = jest.fn();

jest.mock('@/features/auth/auth-provider', () => ({ useAuth: () => ({ user: mockUser }) }));
const mockPush = jest.fn();
jest.mock('expo-router', () => ({
  useLocalSearchParams: () => ({}),
  useRouter: () => ({ push: mockPush, setParams: jest.fn() }),
}));
jest.mock('@/features/timekeeping/api', () => ({
  ...jest.requireActual('@/features/timekeeping/api'),
  listRejectedEvents: jest.fn(async () => ({ count: 0, next: null, previous: null, results: [] })),
}));
jest.mock('@/api/client', () => ({
  apiRequest: (path: string, options: unknown) => mockRequest(path, options),
}));

function staffSession(overrides: Partial<StaffSession>): StaffSession {
  return {
    id: 1,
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
    reviews: [],
    ...overrides,
  } as StaffSession;
}

beforeEach(() => {
  jest.clearAllMocks();
  mockUser = makeUser('manager');
  mockList.mockReturnValue([]);
  mockRequest.mockImplementation(async (path: string) => {
    const results = mockList(path) as StaffSession[];
    return { count: results.length, next: null, previous: null, results };
  });
});

it('opens on the Flagged view, which asks the server for flagged=true', async () => {
  mockList.mockReturnValue([
    staffSession({ id: 1, exception_flags: ['outside_geofence'] }),
    staffSession({ id: 2, exception_flags: ['outside_geofence'], review_status: 'approved' }),
  ]);
  await render(<StaffAttendanceScreen />);

  await waitFor(() => expect(screen.getByTestId('session-1')).toBeTruthy());
  expect(mockRequest.mock.calls[0]![0]).toBe('/staff/attendance/?flagged=true');
  expect(screen.getByTestId('session-1')).toHaveTextContent(/Flagged/);
  expect(screen.getByTestId('session-2')).toHaveTextContent(/Approved/);
  expect(screen.getByText(/flags are for information/i)).toBeTruthy();
});

it('keeps the needs-review queue (with pending corrections) as its own tab', async () => {
  await render(<StaffAttendanceScreen />);
  await fireEvent.press(screen.getByText('Needs review'));

  await waitFor(() =>
    expect(mockRequest.mock.calls.some(([p]) => String(p).includes('needs_review=true'))).toBe(
      true,
    ),
  );
  expect(await screen.findByText('Nothing needs review.')).toBeTruthy();
});

it('opens the corrections list from a Corrections button', async () => {
  await render(<StaffAttendanceScreen />);
  await fireEvent.press(screen.getByTestId('open-corrections'));
  expect(mockPush).toHaveBeenCalledWith(expect.stringContaining('/attendance/corrections'));
});

it('shows unflagged, unreviewed sessions as needing no review', async () => {
  mockList.mockReturnValue([staffSession({ id: 3 })]);
  await render(<StaffAttendanceScreen />);
  await fireEvent.press(screen.getByText('All'));

  await waitFor(() => expect(screen.getByTestId('session-3')).toBeTruthy());
  expect(mockRequest).toHaveBeenLastCalledWith('/staff/attendance/', expect.anything());
  expect(screen.getByTestId('session-3')).toHaveTextContent(/No review needed/);
});

it('asks the server for sessions that block payroll with needs_review=true', async () => {
  const { listStaffSessions } = jest.requireActual('@/features/timekeeping/api');
  await listStaffSessions('needs_review', { page_size: 1 });
  expect(mockRequest).toHaveBeenCalledWith(
    '/staff/attendance/?page_size=1&needs_review=true',
    expect.anything(),
  );
});

it('counts pending Client Manager requests in the Corrections button, not in Needs review', async () => {
  const pending = {
    id: 31,
    kind: 'client_manager',
    status: 'pending',
    session: { id: 1, employee: { id: 5, name: 'Ana Crew' }, job: { job_number: 'J-1' } },
  };
  mockRequest.mockImplementation(async (path: string) => {
    if (String(path).includes('/corrections/')) {
      return { count: 2, next: null, previous: null, results: [pending, { ...pending, id: 32 }] };
    }
    return { count: 0, next: null, previous: null, results: [] }; // nothing "needs review"
  });
  await render(<StaffAttendanceScreen />);

  expect(await screen.findByText('Corrections (2 waiting)')).toBeTruthy();
  await fireEvent.press(screen.getByText('Needs review'));
  expect(await screen.findByText('Nothing needs review.')).toBeTruthy();
});
