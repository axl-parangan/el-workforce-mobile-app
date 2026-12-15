/**
 * Lunch corrections (ADR 013, lunch addendum): the employee's request for a day, withdrawing,
 * the Manager/Admin list, detail, decision and direct change, plain-language errors and the
 * online-only rule. The API client is mocked at the HTTP layer.
 */
import { fireEvent, screen, waitFor } from '@testing-library/react-native';
import { Alert } from 'react-native';

import { ApiError } from '@/api/errors';
import { describeError } from '@/api/error-messages';
import type { CurrentUser } from '@/features/auth/schemas';
import type { Session, StaffSession } from '@/features/timekeeping/schemas';
import { makeUser } from '@/test-utils/fixtures';
import { renderWithQuery as render } from '@/test-utils/render';

import { SessionCorrections } from '../components/session-corrections';
import type { Correction, StaffCorrectionDetail } from '../schemas';
import { DirectLunchScreen } from './direct-lunch-screen';
import { RequestLunchScreen } from './lunch-request-screen';
import { StaffCorrectionScreen } from './staff-correction-screen';
import { StaffCorrectionsScreen } from './staff-corrections-screen';

let mockUser: CurrentUser;
let mockOnline: boolean | undefined = true;
let mockParams: Record<string, string> = { sessionId: '5' };
let mockSession: Session;
let mockStaffSession: StaffSession;
const mockRequest = jest.fn();
const mockBack = jest.fn();
const mockPush = jest.fn();

jest.mock('@/features/auth/auth-provider', () => ({ useAuth: () => ({ user: mockUser }) }));
jest.mock('@/hooks/use-network-status', () => ({
  useNetworkStatus: () => ({ isOnline: mockOnline }),
}));
jest.mock('expo-router', () => ({
  Stack: { Screen: () => null },
  useLocalSearchParams: () => mockParams,
  useRouter: () => ({ back: mockBack, push: mockPush }),
}));
jest.mock('@/api/client', () => ({
  apiRequest: (path: string, options?: unknown) => mockRequest(path, options),
}));
jest.mock('@/features/timekeeping/hooks', () => ({
  useMySession: () => ({
    data: { data: mockSession, fetchedAt: new Date().toISOString(), fromCache: false },
    isPending: false,
    error: null,
  }),
}));
jest.mock('@/features/attendance/hooks', () => ({
  useStaffSession: () => ({ data: mockStaffSession, isPending: false, error: null }),
}));

const REASON = 'I tapped the wrong lunch choice.';

function makeSession(workday: Session['workday'] = null): Session {
  return {
    id: 5,
    employee: { id: 20, name: 'Demo worker' },
    job: { id: 1, job_number: 'J-1', name: 'Tower' },
    work_date: '2026-11-24',
    session_status: 'closed',
    review_status: 'not_required',
    exception_flags: [],
    clock_in: null,
    clock_out: null,
    corrected: false,
    lunch_corrected: false,
    lunch_correction_pending: false,
    has_pending_correction: false,
    corrections: [],
    duration_seconds: 30600,
    reviewed_by: null,
    reviewed_at: null,
    workday,
  } as unknown as Session;
}

const UNPAID_DAY = {
  finished: true,
  lunch: 'unpaid',
  recorded_lunch: 'unpaid',
  lunch_was_corrected: false,
  finished_at: '2026-11-24T16:30:00-05:00',
  is_final_session: true,
  carries_lunch: true,
} as const;

let alertSpy: jest.SpyInstance;

beforeEach(() => {
  jest.clearAllMocks();
  mockUser = makeUser('worker');
  mockOnline = true;
  mockParams = { sessionId: '5' };
  mockSession = makeSession(UNPAID_DAY);
  mockRequest.mockResolvedValue({});
  alertSpy = jest
    .spyOn(Alert, 'alert')
    .mockImplementation((_t, _m, buttons) => buttons?.at(-1)?.onPress?.());
});
afterEach(() => alertSpy.mockRestore());

const sent = () =>
  mockRequest.mock.calls.find(([path]) => /lunch-correction|corrections\/$/.test(String(path)));

// --- The employee's request ----------------------------------------------------------------------

describe('an employee changing a day’s lunch', () => {
  it('shows the current choice and preselects nothing', async () => {
    await render(<RequestLunchScreen />);
    expect(screen.getByTestId('lunch-current')).toHaveTextContent('Currently: Unpaid lunch');
    expect(screen.queryByTestId('lunch-selected')).toBeNull();
    expect(screen.getByText('Paid lunch')).toBeTruthy();
    expect(screen.getByText('Unpaid lunch')).toBeTruthy();
  });

  it('says so when the day was never finished (C4), and the request adds the choice', async () => {
    mockSession = makeSession(null);
    await render(<RequestLunchScreen />);
    expect(screen.getByTestId('lunch-current')).toHaveTextContent(
      'No lunch recorded (the day was not finished)',
    );

    await fireEvent.press(screen.getByTestId('lunch-unpaid'));
    await fireEvent.changeText(screen.getByTestId('lunch-reason'), REASON);
    await fireEvent.press(screen.getByTestId('lunch-submit'));

    await waitFor(() => expect(sent()).toBeTruthy());
    expect(sent()![0]).toBe('/timekeeping/workdays/2026-11-24/lunch-correction/');
    expect(sent()![1]).toMatchObject({
      method: 'POST',
      body: { requested_lunch: 'unpaid', reason: REASON },
    });
    await waitFor(() => expect(mockBack).toHaveBeenCalled());
  });

  it('sends paid for an unpaid day, with the trimmed reason', async () => {
    await render(<RequestLunchScreen />);
    await fireEvent.press(screen.getByTestId('lunch-paid'));
    expect(screen.getByTestId('lunch-selected')).toHaveTextContent('Selected: Paid lunch');
    await fireEvent.changeText(screen.getByTestId('lunch-reason'), `  ${REASON}  `);
    await fireEvent.press(screen.getByTestId('lunch-submit'));

    await waitFor(() => expect(sent()).toBeTruthy());
    expect(sent()![1].body).toEqual({ requested_lunch: 'paid', reason: REASON });
  });

  it('shows what was recorded when a correction changed it', async () => {
    mockSession = makeSession({
      ...UNPAID_DAY,
      lunch: 'paid',
      recorded_lunch: 'unpaid',
      lunch_was_corrected: true,
    });
    await render(<RequestLunchScreen />);
    expect(screen.getByTestId('lunch-current')).toHaveTextContent(
      'Currently: Paid lunch (recorded as unpaid)',
    );
  });

  it('asks for a choice, refuses the lunch the day already has, and checks the reason', async () => {
    await render(<RequestLunchScreen />);
    expect(screen.getByTestId('reason-hint')).toHaveTextContent(/^0 of 10 characters/);

    await fireEvent.changeText(screen.getByTestId('lunch-reason'), REASON);
    await fireEvent.press(screen.getByTestId('lunch-submit'));
    expect(await screen.findByTestId('lunch-choice-error')).toHaveTextContent(
      'Choose paid or unpaid lunch.',
    );

    await fireEvent.press(screen.getByTestId('lunch-unpaid')); // already unpaid
    await fireEvent.press(screen.getByTestId('lunch-submit'));
    expect(await screen.findByTestId('lunch-unchanged')).toBeTruthy();

    await fireEvent.press(screen.getByTestId('lunch-paid'));
    await fireEvent.changeText(screen.getByTestId('lunch-reason'), 'too short');
    expect(screen.getByTestId('reason-hint')).toHaveTextContent(/^9 of 10 characters/);
    await fireEvent.press(screen.getByTestId('lunch-submit'));
    expect(await screen.findByText('Give a reason of at least 10 characters.')).toBeTruthy();
    expect(sent()).toBeUndefined();
  });

  it('is disabled offline, with the explanation, and sends nothing', async () => {
    mockOnline = false;
    await render(<RequestLunchScreen />);
    expect(screen.getByTestId('corrections-offline')).toHaveTextContent(
      'Corrections need an internet connection.',
    );
    expect(screen.getByTestId('lunch-submit')).toBeDisabled();
    await fireEvent.press(screen.getByTestId('lunch-submit'));
    expect(sent()).toBeUndefined();
  });

  it.each([
    [
      'session_in_locked_payroll',
      { payroll_run_id: 3, payroll_run_status: 'approved' },
      /approved or paid payroll run, so it can no longer be reviewed or corrected/,
    ],
    ['correction_no_change', undefined, /Nothing would change/],
    ['correction_kind_invalid', undefined, /a lunch needs a finished session on that day/],
    [
      'correction_already_pending',
      { blocked_by: 'time_correction', correction_id: 8 },
      /^A time correction for this day is waiting for a decision\. Change the lunch after it is decided\.$/,
    ],
    [
      'correction_already_pending',
      { blocked_by: 'lunch_correction', correction_id: 8 },
      /lunch change for this day is already waiting/,
    ],
    ['cannot_correct_own_session', undefined, /cannot decide or apply a correction to your own/],
  ])('shows %s in plain language', async (code, details, message) => {
    mockRequest.mockRejectedValue(new ApiError(409, code, 'raw', details));
    await render(<RequestLunchScreen />);
    await fireEvent.press(screen.getByTestId('lunch-paid'));
    await fireEvent.changeText(screen.getByTestId('lunch-reason'), REASON);
    await fireEvent.press(screen.getByTestId('lunch-submit'));

    expect(await screen.findByTestId('lunch-error')).toHaveTextContent(message);
    expect(mockBack).not.toHaveBeenCalled();
  });
});

// --- Status and withdrawing -------------------------------------------------------------------------

function makeCorrection(overrides: Partial<Correction> = {}): Correction {
  return {
    id: 31,
    session_id: 5,
    kind: 'lunch',
    original_time: '2026-11-24T16:30:00-05:00',
    requested_time: null,
    requested_lunch: 'paid',
    original_lunch: 'unpaid',
    reason: REASON,
    travel_minutes: null,
    status: 'pending',
    requested_by: { id: mockUser.id, name: 'Demo worker' },
    decided_by: null,
    decided_at: null,
    decision_note: '',
    created_at: '2026-11-27T09:00:00-05:00',
    requested_after_seconds: 3 * 86400,
    ...overrides,
  };
}

describe('the request on the session', () => {
  it('reads "Lunch: Unpaid → Paid" with its status and the decider’s note', async () => {
    await render(
      <SessionCorrections
        allowWithdraw
        corrections={[
          makeCorrection({ id: 2, status: 'pending' }),
          makeCorrection({
            id: 1,
            status: 'rejected',
            decided_by: { id: 6, name: 'Max Manager' },
            decision_note: 'The phone says unpaid.',
          }),
          makeCorrection({ id: 3, original_lunch: null, status: 'approved' }),
        ]}
      />,
    );
    expect(screen.getByTestId('correction-2')).toHaveTextContent(/Lunch: Unpaid → Paid/);
    expect(screen.getByTestId('correction-2')).toHaveTextContent(/Waiting for a decision/);
    expect(screen.getByTestId('correction-1-note')).toHaveTextContent(
      'Max Manager: The phone says unpaid.',
    );
    expect(screen.getByTestId('correction-3')).toHaveTextContent(/Lunch: None → Paid/);
  });

  it('withdraws a pending lunch request after a confirmation', async () => {
    mockRequest.mockResolvedValue(makeCorrection({ status: 'withdrawn' }));
    await render(<SessionCorrections allowWithdraw corrections={[makeCorrection()]} />);

    await fireEvent.press(screen.getByTestId('withdraw-31'));

    expect(alertSpy.mock.calls[0]![0]).toBe('Withdraw this request?');
    await waitFor(() =>
      expect(mockRequest).toHaveBeenCalledWith(
        '/timekeeping/corrections/31/withdraw/',
        expect.objectContaining({ method: 'POST' }),
      ),
    );
  });

  it('does not withdraw when the confirmation is cancelled', async () => {
    alertSpy.mockImplementation((_t, _m, buttons) => buttons?.[0]?.onPress?.());
    await render(<SessionCorrections allowWithdraw corrections={[makeCorrection()]} />);
    await fireEvent.press(screen.getByTestId('withdraw-31'));
    expect(mockRequest).not.toHaveBeenCalled();
  });
});

// --- Managers and Admins ------------------------------------------------------------------------------

function makeDetail(overrides: Partial<StaffCorrectionDetail> = {}): StaffCorrectionDetail {
  return {
    ...makeCorrection({ requested_by: { id: 2, name: 'Wendy Worker' } }),
    session: {
      id: 5,
      employee: { id: 20, name: 'Wendy Worker' },
      job: { id: 1, job_number: 'J-1', name: 'Tower' },
      work_date: '2026-11-24',
      session_status: 'closed',
    },
    late_refused_clock_outs: [],
    ...overrides,
  };
}

describe('Managers and Admins', () => {
  beforeEach(() => {
    mockUser = makeUser('manager');
    mockParams = { id: '31' };
  });

  it('lists a lunch request as "Lunch: Unpaid → Paid", with how late it came', async () => {
    mockRequest.mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [makeDetail()],
    });
    await render(<StaffCorrectionsScreen />);

    const row = await screen.findByTestId('correction-row-31');
    expect(row).toHaveTextContent(/Wendy Worker · J-1.*Lunch: Unpaid → Paid.*3 days after/);
    await fireEvent.press(row);
    expect(mockPush).toHaveBeenCalledWith('/manager/attendance/corrections/31');
  });

  it('shows the detail: current and requested lunch, the reason and how late', async () => {
    mockRequest.mockResolvedValue(makeDetail());
    await render(<StaffCorrectionScreen />);

    expect(await screen.findByTestId('correction-original-lunch')).toHaveTextContent(
      'Current lunch: Unpaid',
    );
    expect(screen.getByTestId('correction-requested-lunch')).toHaveTextContent(
      'Requested lunch: Paid',
    );
    expect(screen.getByText(`Reason: ${REASON}`)).toBeTruthy();
    expect(screen.getByTestId('correction-after')).toHaveTextContent(
      'Requested 3 days after the end of the day',
    );
    expect(screen.queryByTestId('correction-requested-time')).toBeNull();
  });

  it('says when the day had no recorded lunch', async () => {
    mockRequest.mockResolvedValue(makeDetail({ original_lunch: null }));
    await render(<StaffCorrectionScreen />);
    expect(await screen.findByTestId('correction-original-lunch')).toHaveTextContent(
      'Current lunch: none recorded',
    );
  });

  it('approves with an optional note, after a confirmation', async () => {
    mockRequest.mockResolvedValue(makeDetail());
    await render(<StaffCorrectionScreen />);
    await fireEvent.changeText(await screen.findByTestId('decision-note'), 'Checked.');
    await fireEvent.press(screen.getByTestId('correction-approve'));

    expect(alertSpy.mock.calls[0]![0]).toBe('Approve this correction?');
    await waitFor(() =>
      expect(mockRequest).toHaveBeenCalledWith(
        '/staff/attendance/corrections/31/approve/',
        expect.objectContaining({ body: { decision_note: 'Checked.' } }),
      ),
    );
  });

  it('needs a note to reject', async () => {
    mockRequest.mockResolvedValue(makeDetail());
    await render(<StaffCorrectionScreen />);
    await fireEvent.press(await screen.findByTestId('correction-reject'));
    expect(await screen.findByText('Say why the correction is rejected.')).toBeTruthy();
    expect(mockRequest.mock.calls.some(([p]) => String(p).includes('/reject/'))).toBe(false);

    await fireEvent.changeText(screen.getByTestId('decision-note'), 'The phone says unpaid.');
    await fireEvent.press(screen.getByTestId('correction-reject'));
    await waitFor(() =>
      expect(mockRequest).toHaveBeenCalledWith(
        '/staff/attendance/corrections/31/reject/',
        expect.objectContaining({ body: { decision_note: 'The phone says unpaid.' } }),
      ),
    );
  });

  it('shows a refused approval in plain language, and the request stays', async () => {
    mockRequest.mockImplementation(async (path: string) => {
      if (path.includes('/approve/')) {
        throw new ApiError(409, 'session_in_locked_payroll', 'x', {
          payroll_run_id: 3,
          payroll_run_status: 'approved',
        });
      }
      return makeDetail();
    });
    await render(<StaffCorrectionScreen />);
    await fireEvent.press(await screen.findByTestId('correction-approve'));
    expect(await screen.findByTestId('decision-error')).toHaveTextContent(
      /can no longer be reviewed or corrected/,
    );
    expect(screen.getByTestId('correction-approve')).toBeTruthy();
  });

  it('disables deciding offline', async () => {
    mockOnline = false;
    mockRequest.mockResolvedValue(makeDetail());
    await render(<StaffCorrectionScreen />);
    expect(await screen.findByTestId('correction-approve')).toBeDisabled();
    expect(screen.getByTestId('correction-reject')).toBeDisabled();
  });
});

describe('a direct lunch change', () => {
  function makeStaffSession(employeeId: number): StaffSession {
    return {
      ...makeSession(UNPAID_DAY),
      id: 9,
      employee: { id: employeeId, name: 'Wendy Worker' },
      payroll_status: 'unpaid',
      reviews: [],
    } as unknown as StaffSession;
  }

  beforeEach(() => {
    mockUser = makeUser('manager');
    mockParams = { sessionId: '9' };
    mockStaffSession = makeStaffSession(20);
  });

  it('applies after a confirmation, using the session only to name the day', async () => {
    await render(<DirectLunchScreen />);
    expect(screen.getByTestId('lunch-current')).toHaveTextContent('Currently: Unpaid lunch');

    await fireEvent.press(screen.getByTestId('lunch-paid'));
    await fireEvent.changeText(screen.getByTestId('lunch-reason'), REASON);
    await fireEvent.press(screen.getByTestId('lunch-submit'));

    expect(alertSpy.mock.calls[0]![0]).toBe('Change this lunch now?');
    await waitFor(() =>
      expect(mockRequest).toHaveBeenCalledWith(
        '/staff/attendance/9/corrections/',
        expect.objectContaining({
          method: 'POST',
          body: { kind: 'lunch', requested_lunch: 'paid', reason: REASON },
        }),
      ),
    );
    await waitFor(() => expect(mockBack).toHaveBeenCalled());
  });

  it('does nothing when the confirmation is cancelled', async () => {
    alertSpy.mockImplementation((_t, _m, buttons) => buttons?.[0]?.onPress?.());
    await render(<DirectLunchScreen />);
    await fireEvent.press(screen.getByTestId('lunch-paid'));
    await fireEvent.changeText(screen.getByTestId('lunch-reason'), REASON);
    await fireEvent.press(screen.getByTestId('lunch-submit'));
    expect(mockRequest).not.toHaveBeenCalled();
  });

  it('is not offered on your own day', async () => {
    mockUser = makeUser('manager', { employee: { id: 20, name: 'Demo manager' } });
    await render(<DirectLunchScreen />);
    expect(screen.getByTestId('own-session')).toHaveTextContent(
      /cannot change your own attendance directly/,
    );
    expect(screen.queryByTestId('lunch-submit')).toBeNull();
  });

  it('refuses users without attendance.review', async () => {
    mockUser = makeUser('leadhand');
    await render(<DirectLunchScreen />);
    expect(screen.getByText(/Only Managers and Admins can change/)).toBeTruthy();
    expect(screen.queryByTestId('lunch-submit')).toBeNull();
  });

  it('is disabled offline', async () => {
    mockOnline = false;
    await render(<DirectLunchScreen />);
    expect(screen.getByTestId('lunch-submit')).toBeDisabled();
    expect(screen.getByTestId('corrections-offline')).toBeTruthy();
  });
});

it('describes the blocked-by details without a details object', () => {
  expect(describeError(new ApiError(409, 'correction_already_pending', 'x'))).toMatch(
    /already has a correction waiting/,
  );
});
