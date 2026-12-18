import { fireEvent, screen } from '@testing-library/react-native';

import type { CurrentUser } from '@/features/auth/schemas';
import type { StaffSession } from '@/features/timekeeping/schemas';
import { makeUser } from '@/test-utils/fixtures';
import { renderWithQuery as render } from '@/test-utils/render';

import { StaffSessionScreen } from './staff-session-screen';

let mockUser: CurrentUser;
let mockSession: StaffSession;
const mockReview = jest.fn();
const mockPush = jest.fn();

jest.mock('@/features/auth/auth-provider', () => ({ useAuth: () => ({ user: mockUser }) }));
jest.mock('expo-router', () => ({
  Stack: { Screen: () => null },
  useLocalSearchParams: () => ({ id: '9' }),
  useRouter: () => ({ push: mockPush }),
}));
jest.mock('@/features/timekeeping/api', () => ({
  reviewSession: (...args: unknown[]) => mockReview(...args),
}));
jest.mock('../hooks', () => ({
  useStaffSession: () => ({
    data: mockSession,
    isPending: false,
    isRefetching: false,
    error: null,
    refetch: jest.fn(),
  }),
}));

function staffSession(overrides: Partial<StaffSession> = {}): StaffSession {
  return {
    id: 9,
    employee: { id: 555, name: 'Ana Crew' },
    job: { id: 1, job_number: 'J-1', name: 'Tower' },
    work_date: '2026-11-24',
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
    payroll_status: 'unpaid',
    ...overrides,
  } as StaffSession;
}

beforeEach(() => {
  mockReview.mockReset();
  mockUser = makeUser('manager');
});

it.each(['approved', 'paid'] as const)(
  'disables the review buttons, with an explanation, for a session in a %s run',
  async (status) => {
    mockSession = staffSession({ payroll_status: status });
    await render(<StaffSessionScreen />);

    expect(screen.getByTestId('review-locked')).toHaveTextContent(
      `This session is in a ${status} payroll run, so its review can no longer change.`,
    );
    expect(screen.getByTestId('approve')).toBeDisabled();
    expect(screen.getByTestId('reject')).toBeDisabled();
    await fireEvent.press(screen.getByTestId('reject'));
    expect(mockReview).not.toHaveBeenCalled();
  },
);

it.each(['unpaid', 'draft'] as const)('allows review of a %s session', async (status) => {
  mockSession = staffSession({ payroll_status: status });
  await render(<StaffSessionScreen />);

  expect(screen.queryByTestId('review-locked')).toBeNull();
  expect(screen.getByTestId('approve')).toBeEnabled();
});

it('keeps hiding the form from Crew Leaders, whatever the payroll status', async () => {
  mockUser = makeUser('leadhand');
  mockSession = staffSession({ payroll_status: 'paid' });
  await render(<StaffSessionScreen />);

  expect(screen.queryByTestId('approve')).toBeNull();
  expect(screen.getByText('Managers and Admins review attendance.')).toBeTruthy();
});

it('offers a direct correction on someone else’s session', async () => {
  mockSession = staffSession();
  await render(<StaffSessionScreen />);
  expect(screen.getByTestId('direct-correction')).toBeEnabled();
});

it('hides the direct correction on your own session', async () => {
  mockUser = makeUser('manager', { employee: { id: 555, name: 'Me' } });
  mockSession = staffSession();
  await render(<StaffSessionScreen />);
  expect(screen.queryByTestId('direct-correction')).toBeNull();
});

it('disables the direct correction for a session in a locked payroll run', async () => {
  mockSession = staffSession({ payroll_status: 'approved' });
  await render(<StaffSessionScreen />);
  expect(screen.getByTestId('direct-correction')).toBeDisabled();
  expect(screen.getByTestId('correction-locked')).toBeTruthy();
});

// --- Change lunch for this day (ADR 013, lunch addendum) -------------------------------------

it('offers a direct lunch change on someone else’s session, and opens it', async () => {
  mockSession = staffSession();
  await render(<StaffSessionScreen />);

  expect(screen.getByTestId('direct-lunch')).toBeEnabled();
  await fireEvent.press(screen.getByTestId('direct-lunch'));
  expect(mockPush).toHaveBeenCalledWith('/manager/attendance/lunch?sessionId=9');
});

it('hides the lunch change on your own session', async () => {
  mockUser = makeUser('manager', { employee: { id: 555, name: 'Me' } });
  mockSession = staffSession();
  await render(<StaffSessionScreen />);
  expect(screen.queryByTestId('direct-lunch')).toBeNull();
});

it('disables the lunch change for a day in a locked payroll run', async () => {
  mockSession = staffSession({ payroll_status: 'paid' });
  await render(<StaffSessionScreen />);
  expect(screen.getByTestId('direct-lunch')).toBeDisabled();
});

it('shows the day’s lunch to the reviewer', async () => {
  mockSession = staffSession();
  await render(<StaffSessionScreen />);
  expect(screen.getByTestId('lunch-card')).toHaveTextContent(
    /No lunch recorded \(the day was not finished\)/,
  );
});

it('offers a direct Client Manager change on someone else’s session, even in a locked payroll run', async () => {
  mockSession = staffSession({ payroll_status: 'paid' });
  await render(<StaffSessionScreen />);
  expect(screen.getByTestId('direct-client-manager')).toBeEnabled(); // pay-neutral
  await fireEvent.press(screen.getByTestId('direct-client-manager'));
  expect(mockPush).toHaveBeenCalledWith('/manager/attendance/client-manager?sessionId=9');
});

it('hides the Client Manager change on your own session', async () => {
  mockUser = makeUser('manager', { employee: { id: 555, name: 'Me' } });
  mockSession = staffSession();
  await render(<StaffSessionScreen />);
  expect(screen.queryByTestId('direct-client-manager')).toBeNull();
});

it('hides the Client Manager change from Crew Leaders', async () => {
  mockUser = makeUser('leadhand');
  mockSession = staffSession();
  await render(<StaffSessionScreen />);
  expect(screen.queryByTestId('direct-client-manager')).toBeNull();
});
