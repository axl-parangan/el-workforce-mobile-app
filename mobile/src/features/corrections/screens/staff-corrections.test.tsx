/**
 * Manager and Admin corrections (ADR 013): the list (pending first), the detail with
 * the late refused clock-outs, approve and reject (a note is required to reject),
 * direct corrections (never on your own session), and online-only behaviour.
 */
import { fireEvent, screen, waitFor } from '@testing-library/react-native';
import { Alert } from 'react-native';

import { ApiError } from '@/api/errors';
import type { CurrentUser } from '@/features/auth/schemas';
import type { StaffSession } from '@/features/timekeeping/schemas';
import { makeUser } from '@/test-utils/fixtures';
import { renderWithQuery as render } from '@/test-utils/render';

import type { StaffCorrectionDetail } from '../schemas';
import { DirectCorrectionScreen } from './direct-correction-screen';
import { StaffCorrectionScreen } from './staff-correction-screen';
import { StaffCorrectionsScreen } from './staff-corrections-screen';

let mockUser: CurrentUser;
let mockOnline: boolean | undefined = true;
let mockParams: Record<string, string> = { id: '31' };
let mockStaffSession: StaffSession;
const mockRequest = jest.fn();
const mockPush = jest.fn();
const mockBack = jest.fn();

jest.mock('@/features/auth/auth-provider', () => ({ useAuth: () => ({ user: mockUser }) }));
jest.mock('@/hooks/use-network-status', () => ({
  useNetworkStatus: () => ({ isOnline: mockOnline }),
}));
jest.mock('expo-router', () => ({
  Stack: { Screen: () => null },
  useLocalSearchParams: () => mockParams,
  useRouter: () => ({ push: mockPush, back: mockBack }),
}));
jest.mock('@/api/client', () => ({
  apiRequest: (path: string, options?: unknown) => mockRequest(path, options),
}));
jest.mock('@/features/attendance/hooks', () => ({
  useStaffSession: () => ({ data: mockStaffSession, isPending: false, error: null }),
}));

const REASON = 'Phone died before the end of the shift.';

function makeDetail(overrides: Partial<StaffCorrectionDetail> = {}): StaffCorrectionDetail {
  return {
    id: 31,
    session_id: 5,
    kind: 'close_open_session',
    original_time: null,
    requested_time: '2026-11-24T16:00:00-05:00',
    reason: REASON,
    travel_minutes: 30,
    status: 'pending',
    requested_by: { id: 2, name: 'Wendy Worker' },
    decided_by: null,
    decided_at: null,
    decision_note: '',
    created_at: '2026-11-27T09:00:00-05:00',
    requested_after_seconds: 3 * 86400 + 3600,
    session: {
      id: 5,
      employee: { id: 20, name: 'Wendy Worker' },
      job: { id: 1, job_number: 'J-1', name: 'Tower' },
      work_date: '2026-11-24',
      session_status: 'open',
    },
    late_refused_clock_outs: [],
    ...overrides,
  };
}

let mockDetail: StaffCorrectionDetail;
let alertSpy: jest.SpyInstance;

beforeEach(() => {
  jest.clearAllMocks();
  mockUser = makeUser('manager');
  mockOnline = true;
  mockParams = { id: '31' };
  mockDetail = makeDetail();
  mockRequest.mockImplementation(async (path: string) => {
    if (path === '/staff/attendance/corrections/31/') return mockDetail;
    if (path.startsWith('/staff/attendance/corrections/?')) {
      return { count: 3, next: null, previous: null, results: LIST };
    }
    return mockDetail;
  });
  alertSpy = jest
    .spyOn(Alert, 'alert')
    .mockImplementation((_t, _m, buttons) => buttons?.at(-1)?.onPress?.());
});
afterEach(() => alertSpy.mockRestore());

const LIST = [
  { ...makeDetail({ id: 1, status: 'approved' }), requested_after_seconds: 120 },
  { ...makeDetail({ id: 2, status: 'pending' }), requested_after_seconds: 3 * 86400 },
  {
    ...makeDetail({
      id: 3,
      status: 'pending',
      kind: 'clock_out',
      original_time: '2026-11-24T12:00:00-05:00',
      requested_time: '2026-11-24T13:30:00-05:00',
      session: { ...makeDetail().session, employee: { id: 21, name: 'Bo Field' } },
    }),
    requested_after_seconds: 7200,
  },
];

// --- The list -----------------------------------------------------------------------------------

it('lists pending requests first, with original vs requested and how late', async () => {
  await render(<StaffCorrectionsScreen />);

  const rows = await screen.findAllByTestId(/^correction-row-/);
  expect(rows.map((r) => r.props.testID)).toEqual([
    'correction-row-2',
    'correction-row-3',
    'correction-row-1',
  ]);
  expect(screen.getByTestId('correction-row-2')).toHaveTextContent(
    /Wendy Worker · J-1.*Close the open session: Nov 24, 16:00.*3 days after.*Waiting for a decision/,
  );
  expect(screen.getByTestId('correction-row-3')).toHaveTextContent(
    /Bo Field.*Clock-out time: Nov 24, 12:00 → Nov 24, 13:30.*2 hours after/,
  );
  expect(screen.getByTestId('correction-row-1')).toHaveTextContent(/Approved/);
});

it('opens a request from the list', async () => {
  await render(<StaffCorrectionsScreen />);
  await fireEvent.press(await screen.findByTestId('correction-row-2'));
  expect(mockPush).toHaveBeenCalledWith('/manager/attendance/corrections/2');
});

it('refuses Crew Leaders and Employees, without calling the API', async () => {
  for (const role of ['leadhand', 'worker'] as const) {
    mockUser = makeUser(role);
    const { unmount } = await render(<StaffCorrectionsScreen />);
    expect(
      screen.getByText('Only Managers and Admins decide attendance corrections.'),
    ).toBeTruthy();
    await unmount();
  }
  expect(mockRequest).not.toHaveBeenCalled();
});

// --- The detail ---------------------------------------------------------------------------------------

it('shows original vs requested, the reason, travel and how late the request came', async () => {
  await render(<StaffCorrectionScreen />);

  expect(await screen.findByTestId('correction-original-time')).toHaveTextContent(
    'Recorded: no clock-out (the session is open)',
  );
  expect(screen.getByTestId('correction-requested-time')).toHaveTextContent(
    'Requested: Nov 24, 16:00',
  );
  expect(screen.getByTestId('correction-after')).toHaveTextContent(
    'Requested 3 days after the time being corrected',
  );
  expect(screen.getByText(`Reason: ${REASON}`)).toBeTruthy();
  expect(screen.getByText('Travel: 30 min')).toBeTruthy();
});

it('shows the late refused clock-outs with a note that one may hold the real time', async () => {
  mockDetail = makeDetail({
    late_refused_clock_outs: [
      {
        captured_at: '2026-11-24T16:05:00-05:00',
        received_at: '2026-11-27T10:00:00-05:00',
        code: 'no_open_session',
      },
    ],
  });
  await render(<StaffCorrectionScreen />);

  const card = await screen.findByTestId('late-refused');
  expect(card).toHaveTextContent(/One of them may hold the real time/);
  expect(card).toHaveTextContent(
    /Captured Nov 24, 16:05, received Nov 27, 10:00 · refused: no open session/,
  );
});

it('shows no late-refused card when there are none', async () => {
  await render(<StaffCorrectionScreen />);
  await screen.findByTestId('correction-header');
  expect(screen.queryByTestId('late-refused')).toBeNull();
});

// --- Approve and reject ----------------------------------------------------------------------------------

it('approves with an optional note, after a confirmation', async () => {
  await render(<StaffCorrectionScreen />);
  await fireEvent.changeText(await screen.findByTestId('decision-note'), 'Checked with the crew.');
  await fireEvent.press(screen.getByTestId('correction-approve'));

  expect(alertSpy.mock.calls[0]![0]).toBe('Approve this correction?');
  await waitFor(() =>
    expect(mockRequest).toHaveBeenCalledWith(
      '/staff/attendance/corrections/31/approve/',
      expect.objectContaining({
        method: 'POST',
        body: { decision_note: 'Checked with the crew.' },
      }),
    ),
  );
});

it('approves without a note', async () => {
  await render(<StaffCorrectionScreen />);
  await fireEvent.press(await screen.findByTestId('correction-approve'));
  await waitFor(() =>
    expect(mockRequest).toHaveBeenCalledWith(
      '/staff/attendance/corrections/31/approve/',
      expect.objectContaining({ body: { decision_note: '' } }),
    ),
  );
});

it('requires a note to reject, and sends it', async () => {
  await render(<StaffCorrectionScreen />);
  await fireEvent.press(await screen.findByTestId('correction-reject'));

  expect(await screen.findByText('Say why the correction is rejected.')).toBeTruthy();
  expect(mockRequest.mock.calls.some(([path]) => String(path).includes('/reject/'))).toBe(false);

  await fireEvent.changeText(screen.getByTestId('decision-note'), '  You left at noon.  ');
  await fireEvent.press(screen.getByTestId('correction-reject'));
  await waitFor(() =>
    expect(mockRequest).toHaveBeenCalledWith(
      '/staff/attendance/corrections/31/reject/',
      expect.objectContaining({ body: { decision_note: 'You left at noon.' } }),
    ),
  );
});

it('does nothing when the confirmation is cancelled', async () => {
  alertSpy.mockImplementation((_t, _m, buttons) => buttons?.[0]?.onPress?.());
  await render(<StaffCorrectionScreen />);
  await fireEvent.press(await screen.findByTestId('correction-approve'));
  expect(mockRequest.mock.calls.some(([path]) => String(path).includes('/approve/'))).toBe(false);
});

it('shows a refused decision in plain language', async () => {
  mockRequest.mockImplementation(async (path: string) => {
    if (path.includes('/approve/')) throw new ApiError(409, 'correction_overlaps_session', 'x');
    return mockDetail;
  });
  await render(<StaffCorrectionScreen />);
  await fireEvent.press(await screen.findByTestId('correction-approve'));
  expect(await screen.findByTestId('decision-error')).toHaveTextContent(/would overlap another/);
});

it('offers no decision on your own correction', async () => {
  mockUser = makeUser('manager', { employee: { id: 20, name: 'Demo manager' } });
  await render(<StaffCorrectionScreen />);

  expect(await screen.findByTestId('own-correction')).toHaveTextContent(
    /You cannot decide a correction to your own attendance\./,
  );
  expect(screen.queryByTestId('correction-approve')).toBeNull();
  expect(screen.queryByTestId('correction-reject')).toBeNull();
});

it('shows a decided request with who decided it and their note', async () => {
  mockDetail = makeDetail({
    status: 'rejected',
    decided_by: { id: 6, name: 'Max Manager' },
    decided_at: '2026-11-27T11:00:00-05:00',
    decision_note: 'You left at noon.',
  });
  await render(<StaffCorrectionScreen />);

  expect(await screen.findByTestId('correction-decision')).toHaveTextContent(
    /Rejected.*By Max Manager.*You left at noon\./,
  );
  expect(screen.queryByTestId('decision-form')).toBeNull();
});

it('disables approving and rejecting offline', async () => {
  mockOnline = false;
  await render(<StaffCorrectionScreen />);

  expect(await screen.findByTestId('corrections-offline')).toHaveTextContent(
    'Corrections need an internet connection.',
  );
  expect(screen.getByTestId('correction-approve')).toBeDisabled();
  expect(screen.getByTestId('correction-reject')).toBeDisabled();
});

// --- Direct corrections ------------------------------------------------------------------------------------

function makeStaffSession(employeeId: number): StaffSession {
  return {
    id: 9,
    employee: { id: employeeId, name: 'Wendy Worker' },
    job: { id: 1, job_number: 'J-1', name: 'Tower' },
    work_date: '2026-11-24',
    session_status: 'closed',
    review_status: 'not_required',
    exception_flags: [],
    clock_in: null,
    clock_out: null,
    effective_clock_in_at: '2026-11-24T08:00:00-05:00',
    effective_clock_out_at: '2026-11-24T12:00:00-05:00',
    corrections: [],
    reviews: [],
  } as unknown as StaffSession;
}

it('applies a direct correction to someone else’s session after a confirmation', async () => {
  mockParams = { sessionId: '9' };
  mockStaffSession = makeStaffSession(20);
  mockRequest.mockResolvedValue({});
  await render(<DirectCorrectionScreen />);

  await fireEvent.changeText(screen.getByTestId('correction-hour'), '13');
  await fireEvent.changeText(screen.getByTestId('correction-minute'), '0');
  await fireEvent.changeText(screen.getByTestId('correction-reason'), REASON);
  await fireEvent.press(screen.getByTestId('correction-submit'));

  expect(alertSpy.mock.calls[0]![0]).toBe('Apply this correction now?');
  await waitFor(() =>
    expect(mockRequest).toHaveBeenCalledWith(
      '/staff/attendance/9/corrections/',
      expect.objectContaining({
        method: 'POST',
        body: { kind: 'clock_out', requested_time: '2026-11-24T13:00:00-05:00', reason: REASON },
      }),
    ),
  );
  await waitFor(() => expect(mockBack).toHaveBeenCalled());
});

it('needs a reason for a direct correction too', async () => {
  mockParams = { sessionId: '9' };
  mockStaffSession = makeStaffSession(20);
  await render(<DirectCorrectionScreen />);
  await fireEvent.changeText(screen.getByTestId('correction-hour'), '13');
  await fireEvent.changeText(screen.getByTestId('correction-minute'), '0');
  await fireEvent.changeText(screen.getByTestId('correction-reason'), 'short');
  await fireEvent.press(screen.getByTestId('correction-submit'));

  expect(await screen.findByText('Give a reason of at least 10 characters.')).toBeTruthy();
  expect(mockRequest).not.toHaveBeenCalled();
});

it('offers no direct correction on your own session', async () => {
  mockParams = { sessionId: '9' };
  mockUser = makeUser('manager', { employee: { id: 20, name: 'Demo manager' } });
  mockStaffSession = makeStaffSession(20);
  await render(<DirectCorrectionScreen />);

  expect(screen.getByTestId('own-session')).toHaveTextContent(
    /You cannot correct your own attendance directly\./,
  );
  expect(screen.queryByTestId('correction-submit')).toBeNull();
});

it('refuses users without attendance.review', async () => {
  mockParams = { sessionId: '9' };
  mockUser = makeUser('leadhand');
  mockStaffSession = makeStaffSession(20);
  await render(<DirectCorrectionScreen />);
  expect(screen.getByText(/Only Managers and Admins can correct/)).toBeTruthy();
  expect(screen.queryByTestId('correction-submit')).toBeNull();
});

it('disables a direct correction offline', async () => {
  mockParams = { sessionId: '9' };
  mockOnline = false;
  mockStaffSession = makeStaffSession(20);
  await render(<DirectCorrectionScreen />);
  expect(screen.getByTestId('correction-submit')).toBeDisabled();
  expect(screen.getByTestId('corrections-offline')).toBeTruthy();
});
