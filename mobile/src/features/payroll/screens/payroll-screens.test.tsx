/**
 * Payroll screens (CP-4c): actions by status, plain-language errors, offline,
 * exclusions on drafts only, CSV export, periods and preview. The API client is
 * mocked at the HTTP layer, so the paths the screens call are checked too.
 */
import { fireEvent, screen, waitFor } from '@testing-library/react-native';
import { Alert, Share } from 'react-native';

import { ApiError } from '@/api/errors';
import type { CurrentUser } from '@/features/auth/schemas';
import { makeUser } from '@/test-utils/fixtures';
import { renderWithQuery as render } from '@/test-utils/render';

import { describePayrollError } from '../format';
import { periodsSchema, type PayPeriods, type PayrollPreview, type RunDetail } from '../schemas';
import { PayrollPeriodsScreen } from './periods-screen';
import { PayrollPreviewScreen } from './preview-screen';
import { PayrollRunScreen } from './run-screen';

let mockUser: CurrentUser;
let mockOnline: boolean | undefined = true;
let mockParams: Record<string, string> = { id: '7' };
const mockRequest = jest.fn();
const mockDownload = jest.fn();
const mockPush = jest.fn();
const mockShareAsync = jest.fn();
const mockIsAvailable = jest.fn();
const mockFiles: { uri: string; content: string }[] = [];
let mockWriteFails = false;
jest.mock('expo-sharing', () => ({
  isAvailableAsync: () => mockIsAvailable(),
  shareAsync: (...args: unknown[]) => mockShareAsync(...args),
}));
jest.mock('expo-file-system', () => ({
  Paths: { cache: 'file:///cache' },
  File: class {
    uri: string;
    constructor(dir: string, name: string) {
      this.uri = `${dir}/${name}`;
    }
    create() {}
    async write(content: string) {
      if (mockWriteFails) throw new Error('disk full');
      mockFiles.push({ uri: this.uri, content });
    }
  },
}));
const mockReplace = jest.fn();

jest.mock('@/features/auth/auth-provider', () => ({ useAuth: () => ({ user: mockUser }) }));
jest.mock('@/hooks/use-network-status', () => ({
  useNetworkStatus: () => ({ isOnline: mockOnline }),
}));
jest.mock('expo-router', () => ({
  Stack: { Screen: () => null },
  useLocalSearchParams: () => mockParams,
  useRouter: () => ({ push: mockPush, replace: mockReplace }),
}));
jest.mock('@/api/client', () => ({
  apiRequest: (path: string, options?: unknown) => mockRequest(path, options),
  apiDownloadText: (path: string) => mockDownload(path),
}));

const TOTALS = {
  elapsed_seconds: 30600,
  lunch_deduction_seconds: 1800,
  travel_seconds: 900,
  payable_seconds: 29700,
  hours_paid: '8.2500',
  gross_pay: '206.25',
  adjustment_amount: '0.00',
  final_amount: '206.25',
};

function makeRun(overrides: Partial<RunDetail> = {}): RunDetail {
  return {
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
        hourly_rates: ['25.0000'],
        ...TOTALS,
        jobs: [{ job_id: 9, job_number: 'J-100', client_name: 'Acme Construction', ...TOTALS }],
        days: [{ work_date: '2026-11-24', is_prior_period: false, ...TOTALS, warnings: [] }],
      },
    ],
    totals: TOTALS,
    warnings: [
      {
        employee_id: 1,
        employee_name: 'Ana Crew',
        work_date: '2026-11-24',
        warnings: ['travel_over_3h'],
      },
    ],
    excluded: [
      {
        employee_id: 2,
        employee_name: 'Bo Field',
        work_date: '2026-11-25',
        reasons: ['incomplete'],
        reason_labels: ['Incomplete day'],
        incomplete_reasons: ['open_session'],
        incomplete_labels: ['A session is still open'],
      },
    ],
    events: [
      {
        id: 1,
        action: 'created',
        user: { id: 6, name: 'Max Manager' },
        at: '2026-12-09T10:00:00-05:00',
        reason: '',
        summary_totals: { line_count: 1, payable_hours: '8.2500', final_amount: '206.25' },
      },
    ],
    ...overrides,
  };
}

let mockRun: RunDetail;
let alertSpy: jest.SpyInstance;

beforeEach(() => {
  jest.clearAllMocks();
  mockUser = makeUser('manager');
  mockOnline = true;
  mockParams = { id: '7' };
  mockRun = makeRun();
  mockRequest.mockImplementation(async (path: string) => {
    if (path === '/payroll/runs/7/') return mockRun;
    throw new Error(`unexpected ${path}`);
  });
  // Confirm every dialog by pressing its last button.
  alertSpy = jest
    .spyOn(Alert, 'alert')
    .mockImplementation((_t, _m, buttons) => buttons?.at(-1)?.onPress?.());
});
afterEach(() => alertSpy.mockRestore());

const ACTION_IDS = [
  'payroll-approve',
  'payroll-regenerate',
  'payroll-cancel',
  'payroll-mark-paid',
  'payroll-reopen',
];

function visibleActions() {
  return ACTION_IDS.filter((id) => screen.queryByTestId(id));
}

// --- Actions by status ------------------------------------------------------------------------

it.each([
  ['draft', ['payroll-approve', 'payroll-regenerate', 'payroll-cancel']],
  ['approved', ['payroll-mark-paid', 'payroll-reopen']],
  ['paid', []],
  ['cancelled', []],
] as const)('a %s run offers exactly its actions', async (status, expected) => {
  mockRun = makeRun({ status, ...(status === 'draft' ? {} : { excluded: undefined }) });
  await render(<PayrollRunScreen />);
  await screen.findByTestId('payroll-run-header');
  expect(visibleActions()).toEqual(expected);
});

it('confirms with the totals, then calls the action and shows the new status', async () => {
  mockRequest.mockImplementation(async (path: string) => {
    if (path === '/payroll/runs/7/approve/') {
      mockRun = makeRun({ status: 'approved', excluded: undefined }); // as the server now has it
      return mockRun;
    }
    return mockRun;
  });
  await render(<PayrollRunScreen />);
  await fireEvent.press(await screen.findByTestId('payroll-approve'));

  const [title, message] = alertSpy.mock.calls[0]!;
  expect(title).toBe('Approve this payroll run?');
  expect(message).toContain('Totals: 8.2500 h · $206.25');
  await waitFor(() =>
    expect(mockRequest).toHaveBeenCalledWith('/payroll/runs/7/approve/', expect.anything()),
  );
  expect(await screen.findByText('Approved')).toBeTruthy();
});

it('does nothing when the confirmation is cancelled', async () => {
  alertSpy.mockImplementation((_t, _m, buttons) => buttons?.[0]?.onPress?.());
  await render(<PayrollRunScreen />);
  await fireEvent.press(await screen.findByTestId('payroll-cancel'));
  expect(mockRequest).not.toHaveBeenCalledWith('/payroll/runs/7/cancel/', expect.anything());
});

// --- Errors ------------------------------------------------------------------------------------

it('explains a stale draft and regenerates it from the message', async () => {
  mockRequest.mockImplementation(async (path: string) => {
    if (path === '/payroll/runs/7/approve/') {
      throw new ApiError(409, 'payroll_run_stale', 'stale', { removed_session_ids: [3] });
    }
    if (path === '/payroll/runs/7/regenerate/') return makeRun();
    return mockRun;
  });
  await render(<PayrollRunScreen />);
  await fireEvent.press(await screen.findByTestId('payroll-approve'));

  expect(await screen.findByTestId('payroll-action-error')).toHaveTextContent(
    'Attendance changed since this draft was made. Regenerate it and check again.',
  );
  await fireEvent.press(screen.getByTestId('stale-regenerate'));
  await waitFor(() =>
    expect(mockRequest).toHaveBeenCalledWith('/payroll/runs/7/regenerate/', expect.anything()),
  );
  await waitFor(() => expect(screen.queryByTestId('stale-regenerate')).toBeNull());
});

it('says from when a period can be approved', async () => {
  mockRequest.mockImplementation(async (path: string) => {
    if (path === '/payroll/runs/7/approve/') {
      throw new ApiError(409, 'payroll_period_not_ended', 'not ended', {
        period_end: '2026-12-19',
        approvable_from: '2026-12-20T00:00:00-05:00',
      });
    }
    return mockRun;
  });
  await render(<PayrollRunScreen />);
  await fireEvent.press(await screen.findByTestId('payroll-approve'));

  expect(await screen.findByTestId('payroll-action-error')).toHaveTextContent(
    /^This period can be approved from Dec 20, 00:00\.$/,
  );
  expect(screen.queryByTestId('stale-regenerate')).toBeNull();
});

it('explains a network error', async () => {
  const { NetworkError } = jest.requireActual('@/api/errors');
  mockRequest.mockImplementation(async (path: string) => {
    if (path === '/payroll/runs/7/cancel/') throw new NetworkError('down');
    return mockRun;
  });
  await render(<PayrollRunScreen />);
  await fireEvent.press(await screen.findByTestId('payroll-cancel'));
  expect(await screen.findByTestId('payroll-action-error')).toHaveTextContent(/offline/);
});

// --- Offline -------------------------------------------------------------------------------------

it('disables every action and export while offline', async () => {
  mockOnline = false;
  await render(<PayrollRunScreen />);
  await screen.findByTestId('payroll-run-header');

  expect(screen.getByTestId('payroll-offline')).toHaveTextContent(
    'Payroll actions need an internet connection.',
  );
  for (const id of ['payroll-approve', 'payroll-regenerate', 'payroll-cancel']) {
    expect(screen.getByTestId(id)).toBeDisabled();
  }
  expect(screen.getByTestId('export-summary')).toBeDisabled();
  await fireEvent.press(screen.getByTestId('payroll-approve'));
  expect(alertSpy).not.toHaveBeenCalled();
});

// --- Summary: exclusions, warnings, history ------------------------------------------------------

it('shows exclusions with their labels on drafts', async () => {
  await render(<PayrollRunScreen />);
  expect(await screen.findByTestId('payroll-exclusions')).toHaveTextContent(
    /Bo Field · 2026-11-25.*Incomplete day · A session is still open/,
  );
  expect(screen.getByTestId('payroll-warnings')).toHaveTextContent(/Travel over 3 h/);
  expect(screen.getByTestId('payroll-history')).toHaveTextContent(/Created by Max Manager/);
});

it('labels the lunch warning in plain language', async () => {
  mockRun = makeRun({
    warnings: [
      {
        employee_id: 1,
        employee_name: 'Ana Crew',
        work_date: '2026-11-24',
        warnings: ['lunch_not_fully_deducted'],
      },
    ],
  });
  await render(<PayrollRunScreen />);
  expect(await screen.findByTestId('payroll-warnings')).toHaveTextContent(
    /Ana Crew · 2026-11-24.*Lunch not fully deducted/,
  );
});

it('hides exclusions on approved runs', async () => {
  mockRun = makeRun({ status: 'approved', excluded: undefined });
  await render(<PayrollRunScreen />);
  await screen.findByTestId('payroll-run-header');
  expect(screen.queryByTestId('payroll-exclusions')).toBeNull();
  expect(screen.queryByTestId('payroll-no-exclusions')).toBeNull();
  expect(screen.queryByText('Held back')).toBeNull();
});

it('expands an employee to jobs and days', async () => {
  await render(<PayrollRunScreen />);
  await fireEvent.press(await screen.findByTestId('payroll-employee-1'));
  expect(screen.getByTestId('payroll-employee-1-detail')).toHaveTextContent(
    /J-100 · Acme Construction.*2026-11-24/,
  );
});

// --- Reopen ---------------------------------------------------------------------------------------

it('reopens an approved run only with a reason', async () => {
  mockRun = makeRun({ status: 'approved', excluded: undefined });
  mockRequest.mockImplementation(async (path: string, options?: { body?: unknown }) => {
    if (path === '/payroll/runs/7/reopen/') {
      expect(options?.body).toEqual({ reason: 'Wrong rate' });
      return makeRun();
    }
    return mockRun;
  });
  await render(<PayrollRunScreen />);
  await fireEvent.press(await screen.findByTestId('payroll-reopen'));
  expect(screen.getByTestId('reopen-confirm')).toBeDisabled();

  await fireEvent.changeText(screen.getByTestId('reopen-reason'), '  Wrong rate ');
  await fireEvent.press(screen.getByTestId('reopen-confirm'));

  await waitFor(() =>
    expect(mockRequest).toHaveBeenCalledWith('/payroll/runs/7/reopen/', expect.anything()),
  );
});

// --- Export ------------------------------------------------------------------------------------------

const NAME = (kind: string) => `payroll_2026-11-22_2026-12-05_${kind}_DRAFT.csv`;

describe.each(['summary', 'detail'] as const)('exporting the %s CSV', (kind) => {
  beforeEach(() => {
    mockDownload.mockResolvedValue({ text: 'a,b\n', filename: NAME(kind) });
    mockShareAsync.mockResolvedValue(undefined);
    mockIsAvailable.mockResolvedValue(true);
    mockFiles.length = 0;
    mockWriteFails = false;
  });

  it('writes a .csv file with its BOM to the cache and shares it', async () => {
    await render(<PayrollRunScreen />);
    await fireEvent.press(await screen.findByTestId(`export-${kind}`));

    await waitFor(() => expect(mockShareAsync).toHaveBeenCalled());
    expect(mockDownload).toHaveBeenCalledWith(`/payroll/runs/7/export/?kind=${kind}`);
    expect(mockFiles).toEqual([{ uri: `file:///cache/${NAME(kind)}`, content: '\uFEFFa,b\n' }]);
    expect(mockShareAsync).toHaveBeenCalledWith(
      `file:///cache/${NAME(kind)}`,
      expect.objectContaining({ mimeType: 'text/csv' }),
    );
  });

  it('falls back to sharing the text when file sharing is unavailable', async () => {
    mockIsAvailable.mockResolvedValue(false);
    const share = jest
      .spyOn(Share, 'share')
      .mockResolvedValue({ action: 'sharedAction', activityType: undefined });
    await render(<PayrollRunScreen />);
    await fireEvent.press(await screen.findByTestId(`export-${kind}`));

    await waitFor(() => expect(share).toHaveBeenCalled());
    expect(share).toHaveBeenCalledWith({ title: NAME(kind), message: 'a,b\n' });
    expect(mockShareAsync).not.toHaveBeenCalled();
    share.mockRestore();
  });

  it('falls back to the text when the file cannot be written', async () => {
    mockWriteFails = true;
    const share = jest
      .spyOn(Share, 'share')
      .mockResolvedValue({ action: 'sharedAction', activityType: undefined });
    await render(<PayrollRunScreen />);
    await fireEvent.press(await screen.findByTestId(`export-${kind}`));

    await waitFor(() => expect(share).toHaveBeenCalled());
    expect(mockShareAsync).not.toHaveBeenCalled();
    share.mockRestore();
  });
});

// --- Periods and preview -------------------------------------------------------------------------

const PERIODS: PayPeriods = {
  today: '2026-12-09',
  results: [
    {
      period_start: '2026-11-22',
      period_end: '2026-12-05',
      is_current: false,
      has_ended: true,
      available: true,
      run: { id: 7, status: 'draft' },
    },
    {
      period_start: '2026-12-06',
      period_end: '2026-12-19',
      is_current: true,
      has_ended: false,
      available: true,
      run: null,
    },
  ],
};

const BEFORE_START = {
  period_start: '2026-11-08',
  period_end: '2026-11-21',
  is_current: false,
  has_ended: true,
  available: false,
  run: null,
};

it('lists periods with their run status and opens a run or a preview', async () => {
  mockUser = makeUser('admin');
  mockRequest.mockImplementation(async (path: string) => {
    if (path === '/payroll/periods/') return PERIODS;
    throw new Error(path);
  });
  await render(<PayrollPeriodsScreen />);

  expect(await screen.findByTestId('period-2026-11-22')).toHaveTextContent(/Ended.*Draft/);
  expect(screen.getByTestId('period-2026-12-06')).toHaveTextContent(/Current period.*No run/);
  await fireEvent.press(screen.getByTestId('period-2026-11-22'));
  expect(mockPush).toHaveBeenLastCalledWith('/admin/payroll/runs/7');
  await fireEvent.press(screen.getByTestId('period-2026-12-06'));
  expect(mockPush).toHaveBeenLastCalledWith('/admin/payroll/preview?periodStart=2026-12-06');
});

it('shows a period before the payroll start date without a way to create or preview it', async () => {
  mockUser = makeUser('admin');
  mockRequest.mockImplementation(async (path: string) => {
    if (path === '/payroll/periods/')
      return { ...PERIODS, results: [BEFORE_START, ...PERIODS.results] };
    throw new Error(path);
  });
  await render(<PayrollPeriodsScreen />);

  const row = await screen.findByTestId('period-2026-11-08');
  expect(row).toHaveTextContent(/2026-11-08.*Paid before payroll started in this app.*Not used/);
  await fireEvent.press(row);
  expect(mockPush).not.toHaveBeenCalled();
  // The periods that can be used still open.
  await fireEvent.press(screen.getByTestId('period-2026-12-06'));
  expect(mockPush).toHaveBeenCalledWith('/admin/payroll/preview?periodStart=2026-12-06');
});

it('still opens an existing run of a period before the start date', async () => {
  mockUser = makeUser('admin');
  mockRequest.mockImplementation(async (path: string) => {
    if (path === '/payroll/periods/') {
      return {
        ...PERIODS,
        results: [{ ...BEFORE_START, run: { id: 3, status: 'paid' } }, ...PERIODS.results],
      };
    }
    throw new Error(path);
  });
  await render(<PayrollPeriodsScreen />);

  const row = await screen.findByTestId('period-2026-11-08');
  expect(row).toHaveTextContent(/Paid$/);
  await fireEvent.press(row);
  expect(mockPush).toHaveBeenLastCalledWith('/admin/payroll/runs/3');
});

it('treats an older server without the field as available', async () => {
  const parsed = periodsSchema.parse({
    today: '2026-12-09',
    results: [{ ...PERIODS.results[1], available: undefined }],
  });
  expect(parsed.results[0]?.available).toBe(true);
});

it('explains a refused period in plain language', () => {
  expect(describePayrollError(new ApiError(400, 'payroll_period_before_start', 'x'))).toMatch(
    /starts later than this period/,
  );
});

it('refuses users without payroll.manage, without calling the API', async () => {
  mockUser = makeUser('leadhand');
  await render(<PayrollPeriodsScreen />);
  expect(screen.getByText('Only Managers and Admins can manage payroll.')).toBeTruthy();
  expect(mockRequest).not.toHaveBeenCalled();
});

const PREVIEW: PayrollPreview = {
  period_start: '2026-12-06',
  period_end: '2026-12-19',
  employees: [],
  totals: { ...TOTALS, hours_paid: '0.0000', final_amount: '0.00' },
  warnings: [],
  excluded: [],
};

it('previews a period and creates a draft after confirming', async () => {
  mockParams = { periodStart: '2026-12-06' };
  mockRequest.mockImplementation(async (path: string, options?: { body?: unknown }) => {
    if (path === '/payroll/preview/?period_start=2026-12-06') return PREVIEW;
    if (path === '/payroll/runs/') {
      expect(options?.body).toEqual({ period_start: '2026-12-06' });
      return makeRun({ id: 8 });
    }
    throw new Error(path);
  });
  await render(<PayrollPreviewScreen />);

  expect(await screen.findByTestId('preview-banner')).toHaveTextContent(/nothing is stored/);
  expect(await screen.findByTestId('payroll-no-exclusions')).toBeTruthy();
  await fireEvent.press(screen.getByTestId('payroll-create'));
  await waitFor(() => expect(mockReplace).toHaveBeenCalledWith('/manager/payroll/runs/8'));
});

it('offers the existing run when one already exists', async () => {
  mockParams = { periodStart: '2026-12-06' };
  mockRequest.mockImplementation(async (path: string) => {
    if (path.startsWith('/payroll/preview/')) return PREVIEW;
    throw new ApiError(409, 'payroll_run_exists', 'exists', { run_id: 7, status: 'draft' });
  });
  await render(<PayrollPreviewScreen />);
  await fireEvent.press(await screen.findByTestId('payroll-create'));

  expect(await screen.findByTestId('payroll-action-error')).toHaveTextContent(
    'A payroll run already exists for this period. Open it instead.',
  );
  await fireEvent.press(screen.getByTestId('open-existing-run'));
  expect(mockReplace).toHaveBeenCalledWith('/manager/payroll/runs/7');
});

it('disables creating a draft while offline', async () => {
  mockOnline = false;
  mockParams = { periodStart: '2026-12-06' };
  mockRequest.mockResolvedValue(PREVIEW);
  await render(<PayrollPreviewScreen />);
  expect(await screen.findByTestId('payroll-create')).toBeDisabled();
});
