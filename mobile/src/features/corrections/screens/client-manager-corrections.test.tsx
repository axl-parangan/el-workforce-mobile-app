/**
 * Client Manager corrections (ADR 012, Phase 4 revised): the employee's request, withdrawing,
 * the Manager/Admin direct and crew-wide correction, the Corrections list and the plain-language
 * errors. The API client is mocked at the HTTP layer.
 */
import { fireEvent, screen, waitFor } from '@testing-library/react-native';
import { Alert } from 'react-native';

import { describeError } from '@/api/error-messages';
import { ApiError } from '@/api/errors';
import type { CurrentUser } from '@/features/auth/schemas';
import type { Session, StaffSession } from '@/features/timekeeping/schemas';
import { makeUser } from '@/test-utils/fixtures';
import { renderWithQuery as render } from '@/test-utils/render';

import { SessionCorrections } from '../components/session-corrections';
import type { Correction, StaffCorrectionDetail } from '../schemas';
import { DirectClientManagerScreen } from './client-manager-direct-screen';
import { RequestClientManagerScreen } from './client-manager-request-screen';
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

const BRAD = { id: 8, name: 'Brad George' };
const WILL = { id: 10, name: 'Will Moodie' };
const JANE = { id: 9, name: 'Jane Smith' };
const ACME = { id: 3, name: 'Acme', uses_client_managers: true };
let mockManagers = [BRAD, WILL, JANE];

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
jest.mock('@/features/jobs/hooks', () => ({
  useJob: () => ({
    data: { data: { client: ACME, client_managers: mockManagers } },
    isPending: false,
  }),
}));

const REASON = 'This time was for the other manager.';

function makeSession(overrides: Partial<Session> = {}): Session {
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
    has_pending_correction: false,
    corrections: [],
    client_manager: BRAD,
    client_manager_corrected: false,
    client_manager_correction_pending: false,
    clock_in_batch_sessions: 1,
    ...overrides,
  } as unknown as Session;
}

let alertSpy: jest.SpyInstance;

beforeEach(() => {
  jest.clearAllMocks();
  mockUser = makeUser('worker');
  mockOnline = true;
  mockParams = { sessionId: '5' };
  mockManagers = [BRAD, WILL, JANE];
  mockSession = makeSession();
  mockRequest.mockResolvedValue({});
  alertSpy = jest
    .spyOn(Alert, 'alert')
    .mockImplementation((_t, _m, buttons) => buttons?.at(-1)?.onPress?.());
});
afterEach(() => alertSpy.mockRestore());

const sent = () => mockRequest.mock.calls.find(([path]) => /corrections\/$/.test(String(path)));

async function fill(pick: number) {
  await fireEvent.press(screen.getByTestId(`cm-pick-${pick}`));
  await fireEvent.changeText(screen.getByTestId('cm-reason'), REASON);
  await fireEvent.press(screen.getByTestId('cm-submit'));
}

describe('an employee changing the Client Manager of a session', () => {
  it('shows the current choice, offers the active names, and preselects nothing', async () => {
    await render(<RequestClientManagerScreen />);
    expect(screen.getByTestId('cm-current')).toHaveTextContent('Currently: Brad George');
    expect(screen.getByText('Will Moodie')).toBeTruthy();
    expect(screen.queryByTestId('cm-selected')).toBeNull();
    expect(screen.queryByText('Not sure')).toBeNull(); // a correction cannot clear
    expect(screen.getByTestId('reason-hint')).toHaveTextContent(/^0 of 10 characters/);
  });

  it('says "Not chosen" when the session has no Client Manager', async () => {
    mockSession = makeSession({ client_manager: null });
    await render(<RequestClientManagerScreen />);
    expect(screen.getByTestId('cm-current')).toHaveTextContent('Currently: Not chosen');
  });

  it('sends the request with the trimmed reason and goes back', async () => {
    await render(<RequestClientManagerScreen />);
    await fireEvent.press(screen.getByTestId('cm-pick-10'));
    expect(screen.getByTestId('cm-selected')).toHaveTextContent('Selected: Will Moodie');
    await fireEvent.changeText(screen.getByTestId('cm-reason'), `  ${REASON}  `);
    await fireEvent.press(screen.getByTestId('cm-submit'));

    await waitFor(() => expect(sent()).toBeTruthy());
    expect(sent()![0]).toBe('/timekeeping/sessions/5/corrections/');
    expect(sent()![1]).toMatchObject({
      method: 'POST',
      body: { kind: 'client_manager', requested_client_manager_id: 10, reason: REASON },
    });
    await waitFor(() => expect(mockBack).toHaveBeenCalled());
  });

  it('requires a choice, refuses the current one, and checks the reason', async () => {
    await render(<RequestClientManagerScreen />);
    await fireEvent.changeText(screen.getByTestId('cm-reason'), REASON);
    await fireEvent.press(screen.getByTestId('cm-submit'));
    expect(await screen.findByTestId('cm-choice-error')).toHaveTextContent(
      'Choose a Client Manager.',
    );

    await fireEvent.press(screen.getByTestId('cm-pick-8')); // already Brad
    await fireEvent.press(screen.getByTestId('cm-submit'));
    expect(await screen.findByTestId('cm-unchanged')).toBeTruthy();

    await fireEvent.press(screen.getByTestId('cm-pick-10'));
    await fireEvent.changeText(screen.getByTestId('cm-reason'), 'too short');
    await fireEvent.press(screen.getByTestId('cm-submit'));
    expect(await screen.findByText('Give a reason of at least 10 characters.')).toBeTruthy();
    expect(sent()).toBeUndefined();
  });

  it('never offers the crew-wide option to an employee', async () => {
    mockSession = makeSession({ clock_in_batch_sessions: 5 });
    await render(<RequestClientManagerScreen />);
    expect(screen.queryByTestId('cm-batch')).toBeNull();
  });

  it('is disabled offline, with the explanation', async () => {
    mockOnline = false;
    await render(<RequestClientManagerScreen />);
    expect(screen.getByTestId('corrections-offline')).toBeTruthy();
    expect(screen.getByTestId('cm-submit')).toBeDisabled();
    await fireEvent.press(screen.getByTestId('cm-submit'));
    expect(sent()).toBeUndefined();
  });

  it.each([
    ['correction_client_manager_invalid', undefined, /not active for this job’s client any more/],
    [
      'correction_already_pending',
      { blocked_by: 'client_manager_correction', correction_id: 8 },
      /Client Manager change for this session is already waiting/,
    ],
  ])('shows %s in plain language', async (code, details, message) => {
    mockRequest.mockRejectedValue(new ApiError(409, code, 'raw', details));
    await render(<RequestClientManagerScreen />);
    await fill(10);
    expect(await screen.findByTestId('cm-error')).toHaveTextContent(message);
    expect(mockBack).not.toHaveBeenCalled();
  });
});

function makeCorrection(overrides: Partial<Correction> = {}): Correction {
  return {
    id: 31,
    session_id: 5,
    kind: 'client_manager',
    original_time: null,
    requested_time: null,
    requested_lunch: null,
    original_lunch: null,
    original_client_manager: BRAD,
    requested_client_manager: WILL,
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
  it('reads "Client Manager: Brad George → Will Moodie" with its status', async () => {
    await render(
      <SessionCorrections
        allowWithdraw
        corrections={[makeCorrection(), makeCorrection({ id: 2, original_client_manager: null })]}
      />,
    );
    expect(screen.getByTestId('correction-31')).toHaveTextContent(
      /Client Manager: Brad George → Will Moodie/,
    );
    expect(screen.getByTestId('correction-31')).toHaveTextContent(/Waiting for a decision/);
    expect(screen.getByTestId('correction-2')).toHaveTextContent(
      /Client Manager: Not chosen → Will Moodie/,
    );
  });

  it('withdraws a pending request after a confirmation', async () => {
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
});

describe('Managers and Admins: a direct Client Manager correction', () => {
  function makeStaffSession(employeeId: number, batch = 1): StaffSession {
    return {
      ...makeSession({ clock_in_batch_sessions: batch }),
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

  it('applies one session after a confirmation', async () => {
    await render(<DirectClientManagerScreen />);
    expect(screen.queryByTestId('cm-batch')).toBeNull(); // an individual clock-in
    await fill(10);

    expect(alertSpy.mock.calls[0]![0]).toBe('Change this Client Manager now?');
    await waitFor(() =>
      expect(mockRequest).toHaveBeenCalledWith(
        '/staff/attendance/9/corrections/',
        expect.objectContaining({
          method: 'POST',
          body: { kind: 'client_manager', requested_client_manager_id: 10, reason: REASON },
        }),
      ),
    );
    await waitFor(() => expect(mockBack).toHaveBeenCalled());
  });

  it('does nothing when the confirmation is cancelled', async () => {
    alertSpy.mockImplementation((_t, _m, buttons) => buttons?.[0]?.onPress?.());
    await render(<DirectClientManagerScreen />);
    await fill(10);
    expect(mockRequest).not.toHaveBeenCalled();
  });

  it('is not offered on your own session, nor to users without attendance.review', async () => {
    mockUser = makeUser('manager', { employee: { id: 20, name: 'Demo manager' } });
    await render(<DirectClientManagerScreen />);
    expect(screen.getByTestId('own-session')).toBeTruthy();
    expect(screen.queryByTestId('cm-submit')).toBeNull();
  });

  it('refuses a Crew Leader', async () => {
    mockUser = makeUser('leadhand');
    await render(<DirectClientManagerScreen />);
    expect(screen.getByText(/Only Managers and Admins can change/)).toBeTruthy();
    expect(screen.queryByTestId('cm-submit')).toBeNull();
  });

  describe('for everyone in the clock-in', () => {
    beforeEach(() => {
      mockStaffSession = makeStaffSession(20, 5);
    });

    it('is offered for a group clock-in, says how many sessions, and sends apply_to_batch', async () => {
      mockRequest.mockResolvedValue({
        count: 3,
        results: [makeCorrection(), makeCorrection({ id: 32 }), makeCorrection({ id: 33 })],
        skipped: [
          {
            session_id: 1,
            employee: { id: 1, name: 'Ana Perez' },
            code: 'already_on_requested_manager',
          },
          {
            session_id: 2,
            employee: { id: 2, name: 'Bo Lee' },
            code: 'already_on_requested_manager',
          },
        ],
      });
      await render(<DirectClientManagerScreen />);
      expect(screen.getByTestId('cm-batch')).toHaveTextContent(
        'Apply to everyone in this clock-in (5)',
      );
      await fireEvent.press(screen.getByTestId('cm-batch'));
      expect(screen.getByTestId('cm-batch-note')).toHaveTextContent(/created 5 sessions/);
      await fill(10);

      expect(alertSpy.mock.calls[0]![0]).toBe('Change everyone in this clock-in?');
      expect(alertSpy.mock.calls[0]![1]).toMatch(/all 5 sessions.*already on Will Moodie/s);
      await waitFor(() => expect(sent()).toBeTruthy());
      expect(sent()![1].body).toEqual({
        kind: 'client_manager',
        requested_client_manager_id: 10,
        reason: REASON,
        apply_to_batch: true,
      });
      expect(await screen.findByTestId('batch-changed')).toHaveTextContent(
        'Changed 3 sessions to Will Moodie.',
      );
      expect(screen.getByTestId('batch-skipped')).toHaveTextContent(
        /Skipped 2 \(already on this Client Manager\)/,
      );
      expect(screen.getByText('Ana Perez')).toBeTruthy();
      expect(screen.getByText('Bo Lee')).toBeTruthy();
      await fireEvent.press(screen.getByTestId('batch-done'));
      expect(mockBack).toHaveBeenCalled();
    });

    it('lists the blocked sessions with their reasons, and changes nothing', async () => {
      mockRequest.mockRejectedValue(
        new ApiError(409, 'correction_batch_blocked', 'raw', {
          session_count: 5,
          blocked: [
            {
              session_id: 1,
              employee: { id: 1, name: 'Ana Perez' },
              code: 'correction_already_pending',
            },
            {
              session_id: 2,
              employee: { id: 2, name: 'Bo Lee' },
              code: 'cannot_correct_own_session',
            },
          ],
          skipped: [],
        }),
      );
      await render(<DirectClientManagerScreen />);
      await fireEvent.press(screen.getByTestId('cm-batch'));
      await fill(10);

      const error = await screen.findByTestId('cm-error');
      expect(error).toHaveTextContent(/Nothing was changed\. Blocked:/);
      expect(error).toHaveTextContent(/Ana Perez \(a Client Manager change is already waiting\)/);
      expect(error).toHaveTextContent(/Bo Lee \(your own session\)/);
      expect(mockBack).not.toHaveBeenCalled();
    });

    it('says plainly when every session is already correct', async () => {
      mockRequest.mockRejectedValue(new ApiError(400, 'correction_no_change', 'raw'));
      await render(<DirectClientManagerScreen />);
      await fireEvent.press(screen.getByTestId('cm-batch'));
      await fill(10);
      expect(await screen.findByTestId('cm-error')).toHaveTextContent(/Nothing would change/);
    });
  });
});

describe('Managers and Admins: the Corrections list and detail', () => {
  function makeDetail(): StaffCorrectionDetail {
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
    } as StaffCorrectionDetail;
  }

  beforeEach(() => {
    mockUser = makeUser('manager');
    mockParams = { id: '31' };
  });

  it('lists the request as "Client Manager: Brad George → Will Moodie"', async () => {
    mockRequest.mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [makeDetail()],
    });
    await render(<StaffCorrectionsScreen />);
    expect(await screen.findByTestId('correction-row-31')).toHaveTextContent(
      /Wendy Worker · J-1.*Client Manager: Brad George → Will Moodie/,
    );
  });

  it('shows the current and requested Client Manager on the detail', async () => {
    mockRequest.mockResolvedValue(makeDetail());
    await render(<StaffCorrectionScreen />);
    expect(await screen.findByTestId('correction-original-manager')).toHaveTextContent(
      'Current Client Manager: Brad George',
    );
    expect(screen.getByTestId('correction-requested-manager')).toHaveTextContent(
      'Requested Client Manager: Will Moodie',
    );
  });
});

describe('the new error messages', () => {
  it('explains an inactive Client Manager', () => {
    expect(describeError(new ApiError(400, 'correction_client_manager_invalid', 'x'))).toMatch(
      /not active for this job’s client any more/,
    );
  });

  it('lists the blocked sessions, or falls back without details', () => {
    const blocked = new ApiError(409, 'correction_batch_blocked', 'x', {
      blocked: [
        { session_id: 1, employee: { id: 1, name: 'Ana' }, code: 'correction_kind_invalid' },
        { session_id: 2, employee: { id: 2, name: 'Bo' }, code: 'something_new' },
      ],
    });
    expect(describeError(blocked)).toBe(
      'Nothing was changed. Blocked: Ana (its client does not use Client Managers); Bo (it cannot be corrected).',
    );
    expect(describeError(new ApiError(409, 'correction_batch_blocked', 'x'))).toBe(
      'Nothing was changed: some sessions of this clock-in cannot be corrected.',
    );
  });
});
