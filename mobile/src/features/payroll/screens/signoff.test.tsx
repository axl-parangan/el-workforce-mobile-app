/**
 * Job sign-off on the payroll screens (ADR 014): the badges, Admin vs Manager actions, the
 * confirmation (hours only), revoking with a reason, the blocking groups of a refused approval
 * and the plain-language errors. The API client is mocked at the HTTP layer.
 */
import { fireEvent, screen, waitFor } from '@testing-library/react-native';
import { Alert } from 'react-native';

import { describeError } from '@/api/error-messages';
import { ApiError } from '@/api/errors';
import type { CurrentUser } from '@/features/auth/schemas';
import { makeUser } from '@/test-utils/fixtures';
import { renderWithQuery as render } from '@/test-utils/render';

import { describePayrollError } from '../format';
import { runDetailSchema, type RunDetail } from '../schemas';
import { PayrollRunScreen } from './run-screen';

let mockUser: CurrentUser;
let mockOnline: boolean | undefined = true;
let mockRun: RunDetail;
const mockRequest = jest.fn();

jest.mock('@/features/auth/auth-provider', () => ({ useAuth: () => ({ user: mockUser }) }));
jest.mock('@/hooks/use-network-status', () => ({
  useNetworkStatus: () => ({ isOnline: mockOnline }),
}));
jest.mock('expo-router', () => ({
  Stack: { Screen: () => null },
  useLocalSearchParams: () => ({ id: '7' }),
  useRouter: () => ({ push: jest.fn(), replace: jest.fn() }),
}));
jest.mock('@/api/client', () => ({
  apiRequest: (path: string, options?: unknown) => mockRequest(path, options),
  apiDownloadText: jest.fn(),
}));

const FIGURES = {
  elapsed_seconds: 14400,
  lunch_deduction_seconds: 1800,
  travel_seconds: 900,
  payable_seconds: 13500,
  hours_paid: '3.7500',
  gross_pay: '93.75',
  adjustment_amount: '0.00',
  final_amount: '93.75',
};
const SESSION = {
  session_id: 1,
  job_id: 9,
  job_number: 'J-100',
  client_name: 'Acme Construction',
  clock_in: '2026-11-24T08:00:00-05:00',
  clock_out: '2026-11-24T12:00:00-05:00',
  corrected: false,
  ...FIGURES,
};
const JANE = { id: 9, name: 'Jane Smith' };
const KIM = { id: 10, name: 'Kim Second' };

function group(
  manager: { id: number; name: string } | null,
  state: 'missing' | 'current' | 'stale' | undefined,
  extra: Record<string, unknown> = {},
) {
  return {
    job_id: 9,
    job_number: 'J-100',
    client_id: 3,
    client_name: 'Acme Construction',
    client_uses_client_managers: true,
    client_manager: manager,
    ...(state ? { signoff_state: state, signoff_id: state === 'missing' ? null : 40 } : {}),
    signoff_warning: manager === null ? 'no_client_manager' : null,
    ...FIGURES,
    employees: [
      {
        employee_id: 1,
        employee_name: 'Ana Crew',
        ...FIGURES,
        days: [
          {
            work_date: '2026-11-24',
            is_prior_period: false,
            ...FIGURES,
            warnings: [],
            sessions: [SESSION, { ...SESSION, session_id: 2 }],
          },
        ],
      },
    ],
    ...extra,
  };
}

function makeRun(overrides: Record<string, unknown> = {}): RunDetail {
  return runDetailSchema.parse({
    id: 7,
    period_start: '2026-11-22',
    period_end: '2026-12-05',
    status: 'draft',
    created_by: { id: 6, name: 'Max Manager' },
    created_at: '2026-12-09T10:00:00-05:00',
    approved_by: null,
    approved_at: null,
    paid_at: null,
    approvable_from: '2026-12-06T00:00:00-05:00',
    employees: [
      {
        employee_id: 1,
        employee_name: 'Ana Crew',
        hourly_rates: ['25.00'],
        ...FIGURES,
        jobs: [],
        days: [],
      },
    ],
    jobs: [group(JANE, 'current'), group(KIM, 'stale'), group(null, 'missing')],
    totals: FIGURES,
    warnings: [],
    excluded: [],
    events: [],
    signoff_gate: { applies: true, required_from: '2026-11-22', blocking: [] },
    ...overrides,
  });
}

const BLOCKING = [
  {
    job_id: 9,
    job_number: 'J-100',
    client_name: 'Acme Construction',
    client_manager: KIM,
    state: 'stale',
    reasons: ['sessions_added'],
    warning: null,
    session_count: 2,
    totals: { payable_seconds: 27000 },
    signoff_id: 40,
  },
  {
    job_id: 9,
    job_number: 'J-100',
    client_name: 'Acme Construction',
    client_manager: null,
    state: 'missing',
    reasons: [],
    warning: 'no_client_manager',
    session_count: 2,
    totals: { payable_seconds: 27000 },
    signoff_id: null,
  },
];

async function openJobView() {
  await fireEvent.press(await screen.findByText('By job'));
}

let alertSpy: jest.SpyInstance;
beforeEach(() => {
  jest.clearAllMocks();
  mockUser = makeUser('admin');
  mockOnline = true;
  mockRun = makeRun();
  mockRequest.mockImplementation(async (path: string) => {
    if (path === '/payroll/runs/7/') return mockRun;
    if (path === '/payroll/signoffs/')
      return { id: 41, status: 'active', includes_own_sessions: false };
    return { id: 40, status: 'revoked' };
  });
  alertSpy = jest
    .spyOn(Alert, 'alert')
    .mockImplementation((_t, _m, buttons) => buttons?.at(-1)?.onPress?.());
});
afterEach(() => alertSpy.mockRestore());

const sent = (path: string) => mockRequest.mock.calls.find(([p]) => p === path);

describe('the badges', () => {
  it('shows Signed off, Changed since sign-off and Not signed off on each job group', async () => {
    await render(<PayrollRunScreen />);
    await openJobView();

    expect(screen.getByTestId('signoff-badge-9-9')).toHaveTextContent('Signed off');
    expect(screen.getByTestId('signoff-badge-9-10')).toHaveTextContent('Changed since sign-off');
    expect(screen.getByTestId('signoff-badge-9-none')).toHaveTextContent('Not signed off');
    expect(screen.getByTestId('signoff-no-manager')).toHaveTextContent('No Client Manager');
  });

  it('shows no badge and no actions for an older server without the fields', async () => {
    mockRun = makeRun({ jobs: [group(JANE, undefined)], signoff_gate: undefined });
    await render(<PayrollRunScreen />);
    await openJobView();

    expect(screen.queryByTestId('signoff-badge-9-9')).toBeNull();
    expect(screen.queryByText('Sign off')).toBeNull();
  });
});

describe('Admins and Managers', () => {
  it('lets an Admin sign off a missing group, sign off a stale one again, and revoke a current one', async () => {
    await render(<PayrollRunScreen />);
    await openJobView();

    expect(screen.getByTestId('signoff-sign-9-none')).toHaveTextContent('Sign off');
    expect(screen.getByTestId('signoff-sign-9-10')).toHaveTextContent('Sign off again');
    expect(screen.queryByTestId('signoff-sign-9-9')).toBeNull();
    expect(screen.getByTestId('signoff-revoke-9-9')).toBeTruthy();
  });

  it('shows a Manager the badges only', async () => {
    mockUser = makeUser('manager');
    await render(<PayrollRunScreen />);
    await openJobView();

    expect(screen.getByTestId('signoff-badge-9-9')).toBeTruthy();
    expect(screen.queryByTestId('signoff-sign-9-none')).toBeNull();
    expect(screen.queryByTestId('signoff-sign-9-10')).toBeNull();
    expect(screen.queryByTestId('signoff-revoke-9-9')).toBeNull();
  });

  it('confirms with the hours and session count, never money, then signs the group', async () => {
    await render(<PayrollRunScreen />);
    await openJobView();

    await fireEvent.press(screen.getByTestId('signoff-sign-9-none'));

    expect(alertSpy.mock.calls[0]![0]).toBe('Sign off this job group?');
    const message = String(alertSpy.mock.calls[0]![1]);
    expect(message).toContain('J-100 · No Client Manager');
    expect(message).toContain('3.75 h payable · 2 sessions');
    expect(message).toContain('lunch 0.50 h');
    expect(message).not.toMatch(/\$|gross|pay rate|93\.75/);
    expect(message).toContain('No Client Manager was chosen for this time.');
    await waitFor(() =>
      expect(sent('/payroll/signoffs/')![1]).toMatchObject({
        method: 'POST',
        body: { job_id: 9, client_manager_id: null, period_start: '2026-11-22' },
      }),
    );
  });

  it('sends the Client Manager id for a named group and says when it includes your own sessions', async () => {
    mockRequest.mockImplementation(async (path: string) =>
      path === '/payroll/runs/7/'
        ? mockRun
        : { id: 41, status: 'active', includes_own_sessions: true },
    );
    await render(<PayrollRunScreen />);
    await openJobView();

    await fireEvent.press(screen.getByTestId('signoff-sign-9-10'));

    expect(alertSpy.mock.calls[0]![0]).toBe('Sign off again?');
    await waitFor(() =>
      expect(sent('/payroll/signoffs/')![1].body).toMatchObject({ client_manager_id: 10 }),
    );
    expect(await screen.findByTestId('signoff-own')).toHaveTextContent(
      'This sign-off includes your own sessions.',
    );
  });

  it('needs a reason to revoke, then sends it', async () => {
    await render(<PayrollRunScreen />);
    await openJobView();

    await fireEvent.press(screen.getByTestId('signoff-revoke-9-9'));
    expect(screen.getByTestId('revoke-confirm')).toBeDisabled();
    await fireEvent.changeText(screen.getByTestId('revoke-reason'), '  Counted wrong.  ');
    await fireEvent.press(screen.getByTestId('revoke-confirm'));

    expect(alertSpy.mock.calls[0]![0]).toBe('Revoke this sign-off?');
    await waitFor(() =>
      expect(sent('/payroll/signoffs/40/revoke/')![1]).toMatchObject({
        method: 'POST',
        body: { reason: 'Counted wrong.' },
      }),
    );
  });

  it('disables every action offline', async () => {
    mockOnline = false;
    await render(<PayrollRunScreen />);
    await openJobView();

    expect(screen.getByTestId('signoff-sign-9-none')).toBeDisabled();
    expect(screen.getByTestId('signoff-revoke-9-9')).toBeDisabled();
  });

  it('disables revoking, but not signing again, while the run is approved, and says why', async () => {
    mockRun = makeRun({ status: 'approved', excluded: undefined });
    await render(<PayrollRunScreen />);
    await openJobView();

    expect(screen.getByTestId('signoff-revoke-9-9')).toBeDisabled();
    expect(screen.getByTestId('signoff-sign-9-10')).toBeEnabled(); // replacing a stale one
    expect(screen.getByTestId('signoff-sign-9-none')).toBeEnabled();
    expect(screen.getAllByTestId('signoff-locked').length).toBeGreaterThan(0);
  });

  it('shows the server’s refusal in plain language', async () => {
    mockRequest.mockImplementation(async (path: string) => {
      if (path === '/payroll/runs/7/') return mockRun;
      throw new ApiError(400, 'signoff_group_empty', 'raw');
    });
    await render(<PayrollRunScreen />);
    await openJobView();
    await fireEvent.press(screen.getByTestId('signoff-sign-9-none'));

    expect(await screen.findByTestId('signoff-error')).toHaveTextContent(
      /no hours for this job and Client Manager/,
    );
  });
});

describe('the approval gate', () => {
  it('lists the blocking groups from the run, each with a shortcut to the group', async () => {
    mockRun = makeRun({ signoff_gate: { applies: true, required_from: null, blocking: BLOCKING } });
    await render(<PayrollRunScreen />);

    const card = await screen.findByTestId('signoff-gate');
    expect(card).toHaveTextContent(/2 groups are not signed off/);
    expect(screen.getByTestId('gate-group-9-10')).toHaveTextContent(
      /Acme Construction · J-100 · Kim Second.*Changed since sign-off \(a session was added\).*2 sessions.*7\.50 h/s,
    );
    expect(screen.getByTestId('gate-group-9-none')).toHaveTextContent(
      /No Client Manager.*Not signed off/s,
    );

    await fireEvent.press(screen.getByTestId('gate-go-9-none'));
    expect(await screen.findByTestId('job-9-detail')).toBeTruthy();
    expect(screen.queryByTestId('payroll-employee-1')).toBeNull(); // now on the By job view
  });

  it('is not shown when the gate does not apply, or nothing blocks, or the run is approved', async () => {
    mockRun = makeRun({
      signoff_gate: { applies: false, required_from: null, blocking: BLOCKING },
    });
    const { unmount } = await render(<PayrollRunScreen />);
    await screen.findByTestId('payroll-run-header');
    expect(screen.queryByTestId('signoff-gate')).toBeNull();
    await unmount();

    mockRun = makeRun();
    await render(<PayrollRunScreen />);
    await screen.findByTestId('payroll-run-header');
    expect(screen.queryByTestId('signoff-gate')).toBeNull();
  });

  it('shows the blocking groups of a refused approval, with the plain message', async () => {
    mockRequest.mockImplementation(async (path: string) => {
      if (path === '/payroll/runs/7/') return mockRun;
      throw new ApiError(409, 'job_signoff_required', 'raw', { groups: BLOCKING });
    });
    await render(<PayrollRunScreen />);
    await fireEvent.press(await screen.findByTestId('payroll-approve'));

    expect(await screen.findByTestId('payroll-action-error')).toHaveTextContent(
      '2 job groups are not signed off, or changed since sign-off. An Admin must sign them off before this run can be approved.',
    );
    expect(screen.getByTestId('gate-group-9-10')).toBeTruthy();
    expect(screen.getByTestId('gate-group-9-none')).toBeTruthy();
    await fireEvent.press(screen.getByTestId('gate-go-9-10'));
    expect(await screen.findByTestId('job-9-detail')).toBeTruthy();
  });
});

describe('the new error messages', () => {
  it.each([
    ['job_signoff_required', 409, /Some job groups are not signed off/],
    ['signoff_locked', 409, /approved or paid.*Reopen the run first/],
    ['signoff_group_empty', 400, /nothing to sign off/],
    ['signoff_not_active', 409, /already revoked/],
  ])('explains %s', (code, status, message) => {
    expect(describeError(new ApiError(status, code, 'raw'))).toMatch(message);
    expect(describePayrollError(new ApiError(status, code, 'raw'))).toMatch(message);
  });

  it('counts the groups of a refused approval, in the singular too', () => {
    const one = new ApiError(409, 'job_signoff_required', 'raw', { groups: [BLOCKING[0]] });
    expect(describePayrollError(one)).toMatch(/^1 job group is not signed off.*sign it off/);
  });
});
