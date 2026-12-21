/**
 * Managers see payroll hours, never money (ADR 005, `payroll.view_pay`). The server omits every
 * money key for a Manager; the screens then render no currency, label, dash or zero in its
 * place. An Admin's payload still shows the money. The API client is mocked.
 */
import { fireEvent, screen } from '@testing-library/react-native';
import { Alert } from 'react-native';

import type { CurrentUser } from '@/features/auth/schemas';
import { makeUser } from '@/test-utils/fixtures';
import { renderWithQuery as render } from '@/test-utils/render';

import { previewSchema, runDetailSchema, runEventSchema } from '../schemas';
import { PayrollPreviewScreen } from './preview-screen';
import { PayrollRunScreen } from './run-screen';

let mockUser: CurrentUser;
let mockParams: Record<string, string> = { id: '7' };
let mockPayload: unknown;
const mockRequest = jest.fn();

jest.mock('@/features/auth/auth-provider', () => ({ useAuth: () => ({ user: mockUser }) }));
jest.mock('@/hooks/use-network-status', () => ({ useNetworkStatus: () => ({ isOnline: true }) }));
jest.mock('expo-router', () => ({
  Stack: { Screen: () => null },
  useLocalSearchParams: () => mockParams,
  useRouter: () => ({ push: jest.fn(), replace: jest.fn() }),
}));
jest.mock('@/api/client', () => ({
  apiRequest: (path: string, options?: unknown) => mockRequest(path, options),
  apiDownloadText: jest.fn(),
}));
jest.mock('expo-sharing', () => ({ isAvailableAsync: jest.fn(), shareAsync: jest.fn() }));
jest.mock('expo-file-system', () => ({ Paths: { cache: 'file:///cache' }, File: class {} }));

const HOURS = {
  elapsed_seconds: 30600,
  lunch_deduction_seconds: 1800,
  travel_seconds: 900,
  payable_seconds: 29700,
  hours_paid: '8.2500',
};
const MONEY = {
  gross_pay: '206.25',
  adjustment_amount: '0.00',
  final_amount: '206.25',
};
const SESSION = {
  session_id: 55,
  job_id: 9,
  job_number: 'J-100',
  client_name: 'Acme Construction',
  clock_in: '2026-11-24T07:00:00-05:00',
  clock_out: '2026-11-24T15:30:00-05:00',
  corrected: false,
  ...HOURS,
  ...MONEY,
};

/** The payload as an Admin gets it: every money key present. */
function adminRun() {
  const figures = { ...HOURS, ...MONEY };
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
        ...figures,
        jobs: [{ job_id: 9, job_number: 'J-100', client_name: 'Acme Construction', ...figures }],
        days: [
          {
            work_date: '2026-11-24',
            is_prior_period: false,
            ...figures,
            warnings: ['travel_over_3h'],
            sessions: [SESSION],
          },
        ],
      },
    ],
    jobs: [
      {
        job_id: 9,
        job_number: 'J-100',
        client_id: 3,
        client_name: 'Acme Construction',
        client_manager: null,
        ...figures,
        employees: [
          {
            employee_id: 1,
            employee_name: 'Ana Crew',
            ...figures,
            days: [
              {
                work_date: '2026-11-24',
                is_prior_period: false,
                ...figures,
                warnings: [],
                sessions: [SESSION],
              },
            ],
          },
        ],
      },
    ],
    totals: figures,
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
        reasons: ['no_hourly_rate'],
        reason_labels: ['No hourly rate set'],
        incomplete_reasons: [],
        incomplete_labels: [],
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
  };
}

const MONEY_KEYS = new Set(['hourly_rates', 'gross_pay', 'adjustment_amount', 'final_amount']);

/** The same payload as a Manager gets it: the keys are gone, at any depth. */
function withoutMoney(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(withoutMoney);
  if (value && typeof value === 'object') {
    return Object.fromEntries(
      Object.entries(value)
        .filter(([key]) => !MONEY_KEYS.has(key))
        .map(([key, item]) => [key, withoutMoney(item)]),
    );
  }
  return value;
}

beforeEach(() => {
  jest.clearAllMocks();
  mockParams = { id: '7' };
  mockRequest.mockImplementation(async () => mockPayload);
  jest.spyOn(Alert, 'alert').mockImplementation(() => undefined);
});
afterEach(() => jest.restoreAllMocks());

/** Opens every expandable row, in both views, and returns all the text that was on screen. */
async function everythingOnScreen(): Promise<string> {
  await fireEvent.press(await screen.findByTestId('payroll-employee-1'));
  await fireEvent.press(screen.getByTestId('day-1-2026-11-24'));
  const byEmployee = wholeScreenText();
  await fireEvent.press(screen.getAllByText('By job')[0]!);
  await fireEvent.press(screen.getByTestId('job-9'));
  await fireEvent.press(screen.getByTestId('job-9-employee-1'));
  return `${byEmployee} || ${wholeScreenText()}`;
}

function wholeScreenText(): string {
  const texts: string[] = [];
  const walk = (node: { children?: unknown[] } | string | null | undefined) => {
    if (typeof node === 'string') texts.push(node);
    else if (node?.children) node.children.forEach((child) => walk(child as never));
  };
  walk(screen.toJSON() as never);
  return texts.join('').replace(/\s+/g, ' ');
}

describe('as a Manager (no money keys in the payload)', () => {
  beforeEach(() => {
    mockUser = makeUser('manager');
    mockPayload = withoutMoney(adminRun());
  });

  it('shows no money on the run screen, expanded everywhere, while every hour stays', async () => {
    await render(<PayrollRunScreen />);
    const text = await everythingOnScreen();

    expect(text).not.toMatch(/\$|Final pay|Gross|djustment|\/h\b|\d\.\d{2}(?!\d)(?! h)/);
    expect(text).toContain('Payable hours');
    expect(screen.getByTestId('total-hours')).toHaveTextContent('8.2500 h');
    expect(screen.queryByTestId('total-final')).toBeNull();
    expect(text).toContain('worked 8.50 h, lunch 0.50 h, travel 0.25 h → 8.2500 h');
    expect(text).toContain('Ana Crew — 8.2500 h');
    expect(text).toContain('Travel over 3 h');
    expect(screen.getByTestId('payroll-exclusions')).toHaveTextContent(/No hourly rate set/);
    expect(screen.getByTestId('payroll-history')).toHaveTextContent(/1 lines · 8\.2500 h$/);
    expect(screen.getByTestId('payroll-history')).not.toHaveTextContent(/\$/);
  });

  it('keeps every draft action, and the confirmation shows hours only', async () => {
    await render(<PayrollRunScreen />);
    for (const id of ['payroll-approve', 'payroll-regenerate', 'payroll-cancel']) {
      expect(await screen.findByTestId(id)).toBeTruthy();
    }
    await fireEvent.press(screen.getByTestId('payroll-approve'));
    const message = (Alert.alert as jest.Mock).mock.calls[0]![1] as string;
    expect(message).toContain('Totals: 8.2500 h');
    expect(message).not.toMatch(/\$|·/);
  });

  it('shows a preview without money, and still offers Create draft', async () => {
    mockParams = { periodStart: '2026-11-22' };
    const {
      id: _id,
      status: _status,
      events: _events,
      ...preview
    } = mockPayload as Record<string, unknown>;
    mockPayload = preview;
    await render(<PayrollPreviewScreen />);
    await screen.findByTestId('payroll-totals');
    expect(wholeScreenText()).not.toMatch(/\$|Final pay|Gross/);
    expect(screen.getByTestId('total-hours')).toHaveTextContent('8.2500 h');
    expect(screen.getByTestId('payroll-create')).toBeTruthy();
  });
});

describe('as an Admin (the money is in the payload)', () => {
  beforeEach(() => {
    mockUser = makeUser('admin');
    mockPayload = adminRun();
  });

  it('still shows the money everywhere', async () => {
    await render(<PayrollRunScreen />);
    const text = await everythingOnScreen();

    expect(screen.getByTestId('total-final')).toHaveTextContent('$206.25');
    expect(text).toContain('Gross $206.25 · adjustments $0.00');
    expect(text).toContain('$25.0000/h');
    expect(text).toContain('Ana Crew — 8.2500 h · $206.25');
    expect(text).toContain('→ 8.2500 h · $206.25');
    expect(screen.getByTestId('payroll-history')).toHaveTextContent(
      /1 lines · 8\.2500 h · \$206\.25/,
    );
  });
});

describe('the schemas', () => {
  it('parse payloads without any money key', () => {
    const run = withoutMoney(adminRun());
    const parsed = runDetailSchema.parse(run);
    expect(parsed.totals.hours_paid).toBe('8.2500');
    expect(parsed.totals.final_amount).toBeUndefined();
    expect(parsed.employees[0]!.hourly_rates).toBeUndefined();
    expect(parsed.events[0]!.summary_totals.final_amount).toBeUndefined();
    const { id: _id, status: _status, events: _events, ...rest } = run as Record<string, unknown>;
    expect(previewSchema.safeParse(rest).success).toBe(true);
    expect(runEventSchema.safeParse((run as { events: unknown[] }).events[0]).success).toBe(true);
  });

  it('still parse the Admin payload with its money', () => {
    const parsed = runDetailSchema.parse(adminRun());
    expect(parsed.totals.final_amount).toBe('206.25');
    expect(parsed.employees[0]!.hourly_rates).toEqual(['25.0000']);
  });
});
