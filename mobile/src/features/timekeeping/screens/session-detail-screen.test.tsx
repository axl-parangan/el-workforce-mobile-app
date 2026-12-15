import { fireEvent, screen } from '@testing-library/react-native';

import type { CurrentUser } from '@/features/auth/schemas';
import { makeUser } from '@/test-utils/fixtures';
import { renderWithQuery as render } from '@/test-utils/render';

import { sessionSchema, type Session } from '../schemas';
import { SessionDetailScreen } from './session-detail-screen';

let mockUser: CurrentUser;
let mockOnline: boolean | undefined = true;
let mockSession: Session;
const mockPush = jest.fn();

jest.mock('@/features/auth/auth-provider', () => ({ useAuth: () => ({ user: mockUser }) }));
jest.mock('@/hooks/use-network-status', () => ({
  useNetworkStatus: () => ({ isOnline: mockOnline }),
}));
jest.mock('expo-router', () => ({
  Stack: { Screen: () => null },
  useLocalSearchParams: () => ({ id: '9' }),
  useRouter: () => ({ push: mockPush }),
}));
jest.mock('../hooks', () => ({
  useMySession: () => ({
    data: { data: mockSession, fetchedAt: new Date().toISOString(), fromCache: false },
    isPending: false,
    isRefetching: false,
    error: null,
    refetch: jest.fn(),
  }),
}));

function session(extra: Record<string, unknown> = {}) {
  return sessionSchema.parse({
    id: 9,
    employee: { id: 5, name: 'Ana Crew' },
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
    ...extra,
  });
}

beforeEach(() => {
  jest.clearAllMocks();
  mockUser = makeUser('worker');
  mockOnline = true;
  mockSession = session();
});

it('offers "Change lunch" for the day, and opens the form for this session', async () => {
  await render(<SessionDetailScreen />);
  await fireEvent.press(screen.getByTestId('change-lunch'));
  expect(mockPush).toHaveBeenCalledWith('/worker/history/lunch?sessionId=9');
});

it('replaces it with the pending note while a lunch change waits for a decision', async () => {
  mockSession = session({ lunch_correction_pending: true });
  await render(<SessionDetailScreen />);
  expect(screen.queryByTestId('change-lunch')).toBeNull();
  expect(screen.getByTestId('lunch-pending')).toBeTruthy();
});

it('keeps it available while a time correction is pending (the server explains the block)', async () => {
  mockSession = session({ has_pending_correction: true });
  await render(<SessionDetailScreen />);
  expect(screen.getByTestId('change-lunch')).toBeEnabled();
  expect(screen.queryByTestId('request-correction')).toBeNull();
});

it('disables it offline, with the explanation', async () => {
  mockOnline = false;
  await render(<SessionDetailScreen />);
  expect(screen.getByTestId('change-lunch')).toBeDisabled();
  expect(screen.getByTestId('corrections-offline')).toBeTruthy();
});
