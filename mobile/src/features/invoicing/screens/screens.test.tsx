/**
 * The invoicing screens (ADR 015): periods, the period view, the invoice detail, and the draft
 * actions. The API client is mocked at the HTTP layer, so the paths the screens call are checked.
 */
import { fireEvent, screen, waitFor } from '@testing-library/react-native';
import { Alert } from 'react-native';

import { ApiError } from '@/api/errors';
import type { CurrentUser } from '@/features/auth/schemas';
import { makeUser } from '@/test-utils/fixtures';
import {
  blocker,
  draftSummary,
  figures,
  invoice,
  issued,
  job,
  line,
  period,
  row,
} from '@/test-utils/invoicing';
import { renderWithQuery as render } from '@/test-utils/render';

import type { InvoiceDetail, PeriodRow } from '../schemas';
import { InvoiceDetailScreen } from './invoice-screen';
import { PeriodBillingScreen } from './period-screen';
import { InvoicingPeriodsScreen } from './periods-screen';

let mockUser: CurrentUser;
let mockOnline: boolean | undefined = true;
let mockParams: Record<string, string> = {};
const mockRequest = jest.fn();
const mockPush = jest.fn();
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
  apiDownloadText: jest.fn(),
}));

let alertSpy: jest.SpyInstance;
beforeEach(() => {
  jest.clearAllMocks();
  mockUser = makeUser('admin');
  mockOnline = true;
  mockParams = {};
  alertSpy = jest
    .spyOn(Alert, 'alert')
    .mockImplementation((_t, _m, buttons) => buttons?.at(-1)?.onPress?.());
});
afterEach(() => alertSpy.mockRestore());

const sent = (path: string) => mockRequest.mock.calls.find(([p]) => p === path);

// --- Periods -----------------------------------------------------------------------------------

const PERIODS = {
  today: '2026-12-09',
  results: [
    {
      available: false,
      period_start: '2026-11-08',
      period_end: '2026-11-21',
      is_current: false,
      has_ended: true,
      run: null,
      invoices: { draft: 0, issued: 0 },
    },
    {
      available: true,
      period_start: '2026-11-22',
      period_end: '2026-12-05',
      is_current: false,
      has_ended: true,
      run: { id: 5, status: 'approved' },
      invoices: { draft: 1, issued: 2 },
    },
    {
      available: true,
      period_start: '2026-12-06',
      period_end: '2026-12-19',
      is_current: true,
      has_ended: false,
      run: null,
      invoices: { draft: 0, issued: 0 },
    },
  ],
};

describe('the periods', () => {
  it('lists the newest period first with its payroll run and invoice counts', async () => {
    mockRequest.mockResolvedValue(PERIODS);
    await render(<InvoicingPeriodsScreen />);

    await screen.findByTestId('invoicing-periods');
    expect(screen.getAllByTestId(/^period-2026-/).map((node) => node.props.testID)).toEqual([
      'period-2026-12-06',
      'period-2026-11-22',
      'period-2026-11-08',
    ]);
    expect(screen.getByTestId('period-2026-11-22')).toHaveTextContent(
      /Payroll: Approved · 1 draft · 2 issued/,
    );
    expect(screen.getByTestId('period-2026-12-06')).toHaveTextContent(/Payroll: No run · 0 drafts/);
    expect(screen.getByTestId('period-2026-12-06')).toHaveTextContent(/Current/);
    expect(screen.getByTestId('period-2026-11-08')).toHaveTextContent(
      /Paid before payroll started in this app/,
    );
  });

  it('opens a period, but not one paid before payroll started', async () => {
    mockRequest.mockResolvedValue(PERIODS);
    await render(<InvoicingPeriodsScreen />);

    await fireEvent.press(await screen.findByTestId('period-2026-11-22'));
    expect(mockPush).toHaveBeenCalledWith('/admin/invoicing/periods/2026-11-22');
    mockPush.mockClear();
    await fireEvent.press(screen.getByTestId('period-2026-11-08'));
    expect(mockPush).not.toHaveBeenCalled();
  });

  it('pages to earlier and later periods', async () => {
    mockRequest.mockResolvedValue(PERIODS);
    await render(<InvoicingPeriodsScreen />);
    await fireEvent.press(await screen.findByTestId('periods-earlier'));
    await waitFor(() =>
      expect(mockRequest).toHaveBeenCalledWith(
        '/invoicing/periods/?around=2026-09-16',
        expect.anything(),
      ),
    );
  });

  it('is refused to anyone without invoicing.view, without calling the API', async () => {
    mockUser = makeUser('leadhand');
    await render(<InvoicingPeriodsScreen />);
    expect(screen.getByText('Only Managers and Admins can see invoicing.')).toBeTruthy();
    expect(mockRequest).not.toHaveBeenCalled();
  });
});

// --- The period view -------------------------------------------------------------------------------

function view(rows: PeriodRow[], extra: Record<string, unknown> = {}) {
  return period({ rows, ...extra });
}

const ROWS = [
  row({
    invoice_state: 'issued',
    invoice: draftSummary({ id: 40, status: 'issued', number: 'INV-2026-0001', state: null }),
  }),
  row({
    client_manager: { id: 10, name: 'Kim Second' },
    invoice_state: 'draft',
    invoice: draftSummary({ id: 41 }),
    blockers: [blocker({ run_status: 'draft' }), blocker({ code: 'group_unsigned' })],
  }),
  row({
    client: { id: 4, name: 'Beta Builders', uses_client_managers: true },
    client_manager: { id: 11, name: 'Bob Other' },
    hours_in_period: figures({ total_hours: '6.00' }),
    blockers: [blocker({ run_status: 'approved' })],
  }),
  row({
    client: { id: 5, name: 'Plain Co', uses_client_managers: false },
    client_manager: null,
    hours_in_period: figures({ total_hours: '3.25' }),
  }),
];

describe('the period view', () => {
  beforeEach(() => {
    mockParams = { start: '2026-11-22' };
  });

  it('shows a row per client and manager in the server’s order, with a badge, hours and blockers', async () => {
    mockRequest.mockResolvedValue(view(ROWS));
    await render(<PeriodBillingScreen />);

    await screen.findByTestId('row-3-9');
    expect(screen.getByTestId('badge-3-9')).toHaveTextContent('Issued INV-2026-0001');
    expect(screen.getByTestId('badge-3-10')).toHaveTextContent('Draft (blocked)');
    expect(screen.getByTestId('badge-4-11')).toHaveTextContent('No invoice');
    expect(screen.getByTestId('hours-3-9')).toHaveTextContent('8.50 h on the invoice');
    expect(screen.getByTestId('hours-4-11')).toHaveTextContent('6.00 h in the period');
    expect(screen.getByTestId('hours-5-none')).toHaveTextContent('3.25 h in the period');
    expect(screen.getByTestId('blocks-3-10')).toHaveTextContent('Payroll draft · 1 not signed off');
    expect(screen.getByTestId('blocks-3-9')).toHaveTextContent('Issued.');
    expect(screen.getByTestId('row-5-none')).toHaveTextContent(/Plain Co/);
    expect(screen.getByTestId('row-5-none')).toHaveTextContent(/No Client Manager/);
    const names = [3, 4, 5].map((id) =>
      screen.getByTestId(`row-${id}-${id === 3 ? 9 : id === 4 ? 11 : 'none'}`),
    );
    expect(names).toHaveLength(3);
    expect(screen.getByTestId('period-run')).toHaveTextContent('Payroll: Approved');
  });

  it('flags an issued invoice that differs, and a draft that is out of date', async () => {
    mockRequest.mockResolvedValue(
      view([
        row({
          invoice_state: 'issued',
          invoice: draftSummary({
            id: 40,
            status: 'issued',
            number: 'INV-2026-0001',
            state: null,
            differs: true,
            differs_reasons: ['payroll_reopened', 'hours_changed'],
          }),
        }),
        row({
          client_manager: { id: 10, name: 'Kim Second' },
          invoice_state: 'draft',
          invoice: draftSummary({ id: 41, state: 'stale', state_reasons: ['group_changed'] }),
          blockers: [blocker({ code: 'draft_stale', reasons: ['group_changed'] })],
        }),
      ]),
    );
    await render(<PeriodBillingScreen />);

    expect(await screen.findByTestId('badge-3-9')).toHaveTextContent(
      'Issued: differs from current hours',
    );
    expect(screen.getByTestId('blocks-3-9')).toHaveTextContent(
      'Differs: the payroll run was reopened; the hours of a group changed. Credit it and make a new one.',
    );
    expect(screen.getByTestId('badge-3-10')).toHaveTextContent('Draft (out of date)');
  });

  it('shows "Draft (ready)" when nothing blocks the draft', async () => {
    mockRequest.mockResolvedValue(
      view([row({ invoice_state: 'draft', invoice: draftSummary(), can_issue: true })]),
    );
    await render(<PeriodBillingScreen />);
    expect(await screen.findByTestId('badge-3-9')).toHaveTextContent('Draft (ready)');
    expect(screen.getByTestId('blocks-3-9')).toHaveTextContent('Nothing blocks it.');
  });

  it('lists the groups that can’t be invoiced with the server’s fix, and says they block nothing', async () => {
    mockRequest.mockResolvedValue(
      view(ROWS, {
        unbillable: [
          {
            job_id: 8,
            job_number: 'J-8',
            client_name: 'Acme Construction',
            client_manager: null,
            state: 'missing',
            reasons: [],
            session_count: 1,
            totals: figures({ total_hours: '1.00' }),
            reason: 'no_client_manager',
            fix: 'Correct the sessions’ Client Manager, then sign the groups off again.',
          },
          {
            job_id: 9,
            job_number: 'J-PENDING',
            client_name: '',
            client_manager: null,
            state: 'missing',
            reasons: [],
            session_count: 1,
            totals: figures({ total_hours: '2.00' }),
            reason: 'no_client',
            fix: 'Assign the job’s client.',
          },
        ],
      }),
    );
    await render(<PeriodBillingScreen />);

    expect(await screen.findByText('Can’t be invoiced')).toBeTruthy();
    expect(screen.getByTestId('unbillable-J-8')).toHaveTextContent(
      'J-8 · Acme ConstructionNo Client Manager: Correct the sessions’ Client Manager, then sign the groups off again.1.00 h',
    );
    expect(screen.getByTestId('unbillable-J-PENDING')).toHaveTextContent(
      'J-PENDING · No clientNo client: Assign the job’s client.2.00 h',
    );
    expect(screen.getByText('These never hold back the invoices above.')).toBeTruthy();
  });

  it('shows the payroll hint when the run is not approved', async () => {
    mockRequest.mockResolvedValue(view([], { run: null }));
    await render(<PeriodBillingScreen />);
    expect(await screen.findByText(/once the period’s payroll run is approved/)).toBeTruthy();
    expect(screen.getByTestId('period-no-rows')).toBeTruthy();
    expect(screen.getByTestId('period-run')).toHaveTextContent('Payroll: No run');
  });

  it('opens an invoice from its row', async () => {
    mockRequest.mockResolvedValue(view(ROWS));
    await render(<PeriodBillingScreen />);
    await fireEvent.press(await screen.findByTestId('open-3-10'));
    expect(mockPush).toHaveBeenCalledWith('/admin/invoicing/invoices/41');
  });
});

describe('Build draft', () => {
  beforeEach(() => {
    mockParams = { start: '2026-11-22' };
  });

  it('is offered to Admins on a row with no invoice only, and builds then opens the draft', async () => {
    mockRequest.mockImplementation(async (path: string) =>
      path === '/invoicing/drafts/' ? invoice({ id: 77 }) : view(ROWS),
    );
    await render(<PeriodBillingScreen />);
    await screen.findByTestId('row-4-11');

    expect(screen.queryByTestId('build-3-9')).toBeNull(); // issued
    expect(screen.queryByTestId('build-3-10')).toBeNull(); // already a draft
    await fireEvent.press(screen.getByTestId('build-4-11'));

    await waitFor(() =>
      expect(sent('/invoicing/drafts/')![1]).toMatchObject({
        method: 'POST',
        body: { client_id: 4, client_manager_id: 11, period_start: '2026-11-22' },
      }),
    );
    await waitFor(() => expect(mockPush).toHaveBeenCalledWith('/admin/invoicing/invoices/77'));
  });

  it('sends a null manager for a client that does not use Client Managers', async () => {
    mockRequest.mockImplementation(async (path: string) =>
      path === '/invoicing/drafts/' ? invoice({ id: 78 }) : view(ROWS),
    );
    await render(<PeriodBillingScreen />);
    await fireEvent.press(await screen.findByTestId('build-5-none'));
    await waitFor(() =>
      expect(sent('/invoicing/drafts/')![1].body).toMatchObject({
        client_id: 5,
        client_manager_id: null,
      }),
    );
  });

  it('is not offered to a Manager', async () => {
    mockUser = makeUser('manager');
    mockRequest.mockResolvedValue(view(ROWS));
    await render(<PeriodBillingScreen />);
    await screen.findByTestId('row-4-11');
    expect(screen.queryByTestId('build-4-11')).toBeNull();
  });

  it('shows the server’s refusal in plain language', async () => {
    mockRequest.mockImplementation(async (path: string) => {
      if (path === '/invoicing/drafts/') throw new ApiError(400, 'invoice_nothing_to_bill', 'raw');
      return view(ROWS);
    });
    await render(<PeriodBillingScreen />);
    await fireEvent.press(await screen.findByTestId('build-4-11'));
    expect(await screen.findByTestId('invoicing-error')).toHaveTextContent(
      'This Client Manager has no hours in this pay period, so there is nothing to invoice.',
    );
    expect(mockPush).not.toHaveBeenCalled();
  });

  it('is disabled offline, with the explanation', async () => {
    mockOnline = false;
    mockRequest.mockResolvedValue(view(ROWS));
    await render(<PeriodBillingScreen />);
    expect(await screen.findByTestId('invoicing-offline')).toHaveTextContent(
      'Invoicing needs an internet connection.',
    );
    expect(await screen.findByTestId('build-4-11')).toBeDisabled();
  });
});

// --- The invoice detail ------------------------------------------------------------------------------

function serve(detail: InvoiceDetail, others: Record<string, unknown> = {}) {
  mockRequest.mockImplementation(async (path: string) => {
    if (path in others) {
      const value = others[path];
      if (value instanceof Error) throw value;
      return value;
    }
    if (path === `/invoicing/invoices/${detail.id}/`) return detail;
    return undefined;
  });
}

describe('the invoice detail', () => {
  beforeEach(() => {
    mockParams = { id: '41' };
  });

  it('shows the header, the jobs with the server’s subtotals, the lines and the total', async () => {
    serve(
      invoice({
        jobs: [
          job({
            lines: [
              line({ session_id: 501, corrected: true }),
              line({
                session_id: 502,
                employee_name: 'Bo Field',
                prior_period: true,
                work_date: '2026-11-10',
                lunch_deduction_seconds: 1800,
                lunch_deducted_hours: '0.50',
                work_hours: '3.50',
                total_hours: '3.75',
              }),
            ],
          }),
          job({ job_id: 8, job_number: 'J-200', lines: [line({ session_id: 503 })] }),
        ],
      }),
    );
    await render(<InvoiceDetailScreen />);

    expect(await screen.findByText('DRAFT')).toBeTruthy();
    expect(screen.getByTestId('invoice-status')).toHaveTextContent('Draft');
    expect(screen.getByTestId('invoice-client')).toHaveTextContent(
      'Acme Construction · Jane Smith',
    );
    expect(screen.getByTestId('invoice-header')).toHaveTextContent(/2026-11-22 → 2026-12-05/);
    expect(screen.getByTestId('invoice-run')).toHaveTextContent('Payroll: Approved');
    expect(screen.getByTestId('job-total-7')).toHaveTextContent(
      'Subtotal: Work 8.00 h · Travel 0.50 h · Total 8.50 h',
    );
    expect(screen.getByTestId('line-501')).toHaveTextContent(/2026-11-24 · Ana Crew · 08:00–12:00/);
    expect(screen.getByTestId('line-hours-501')).toHaveTextContent(
      'Work 4.00 h · Travel 0.25 h · Total 4.25 h · Lunch deducted 0.00 h',
    );
    expect(screen.getByTestId('line-hours-502')).toHaveTextContent(
      'Work 3.50 h · Travel 0.25 h · Total 3.75 h · Lunch deducted 0.50 h',
    );
    expect(screen.getByTestId('corrected-501')).toHaveTextContent('Corrected');
    expect(screen.queryByTestId('prior-period-501')).toBeNull();
    expect(screen.getByTestId('prior-period-502')).toHaveTextContent('Prior period');
    expect(screen.queryByTestId('corrected-502')).toBeNull();
    expect(screen.getByTestId('job-8')).toBeTruthy();
    expect(screen.getByTestId('invoice-total')).toHaveTextContent(
      /2 lines · Work 8\.00 h · Travel 0\.50 h · Total 8\.50 h/,
    );
  });

  it('never adds up hours itself: a total that is not the sum of its lines is shown as sent', async () => {
    serve(
      invoice({
        jobs: [
          job({
            totals: figures({ total_hours: '0.80', work_hours: '0.80', travel_hours: '0.00' }),
            lines: [0, 1, 2].map((i) =>
              line({
                session_id: 600 + i,
                total_hours: '0.27',
                work_hours: '0.27',
                travel_hours: '0.00',
              }),
            ),
          }),
        ],
        total: figures({ total_hours: '0.80', work_hours: '0.80', travel_hours: '0.00' }),
      }),
    );
    await render(<InvoiceDetailScreen />);
    expect(await screen.findByTestId('job-total-7')).toHaveTextContent(/Total 0\.80 h/);
    expect(screen.getByTestId('invoice-total')).toHaveTextContent(/Total 0\.80 h/);
  });

  it('lists the blockers of a draft in plain words, and a stale draft', async () => {
    serve(
      invoice({
        state: 'stale',
        state_reasons: ['signoff_replaced'],
        can_issue: false,
        blockers: [
          blocker({ run_status: 'draft' }),
          blocker({ code: 'group_unsigned', job_number: 'J-101', client_manager: null }),
          blocker({ code: 'draft_stale', reasons: ['signoff_replaced'] }),
        ],
      }),
    );
    await render(<InvoiceDetailScreen />);

    expect(await screen.findByText('Not ready to issue')).toBeTruthy();
    expect(screen.getByTestId('draft-stale')).toHaveTextContent(
      'This draft is out of date (a sign-off was signed again). Refresh it.',
    );
    expect(screen.getByTestId('blocker-payroll_not_approved')).toHaveTextContent(
      /Payroll for this period is draft; it must be approved first\./,
    );
    expect(screen.getByTestId('blocker-group_unsigned')).toHaveTextContent(
      /J-101 · No Client Manager is not signed off\./,
    );
  });

  it('says a ready draft is ready', async () => {
    serve(invoice());
    await render(<InvoiceDetailScreen />);
    expect(await screen.findByText('Ready to issue')).toBeTruthy();
    expect(screen.getByText('Nothing blocks issuing.')).toBeTruthy();
  });

  it('shows the differs reasons of an issued invoice, and its number', async () => {
    serve(issued({ differs: true, differs_reasons: ['payroll_reopened', 'group_removed'] }));
    await render(<InvoiceDetailScreen />);
    expect(await screen.findByText('INV-2026-0001')).toBeTruthy();
    expect(screen.getByTestId('invoice-status')).toHaveTextContent('Issued');
    expect(screen.getByTestId('differs')).toHaveTextContent(
      'This invoice differs from the current hours: the payroll run was reopened; a group on the invoice has no hours any more. It keeps its own copy. To fix it, credit it and make a new one.',
    );
    expect(screen.queryByTestId('blockers')).toBeNull();
  });

  it('links an original to its credit note and back', async () => {
    serve(
      issued({
        status: 'credited',
        credited_by: { id: 52, number: 'CRN-2026-0001', reason: 'Wrong manager.' },
      }),
    );
    await render(<InvoiceDetailScreen />);
    expect(await screen.findByTestId('credited-by')).toHaveTextContent(
      'Credited by CRN-2026-0001: Wrong manager.',
    );
    await fireEvent.press(screen.getByTestId('open-credit-note'));
    expect(mockPush).toHaveBeenCalledWith('/admin/invoicing/invoices/52');
  });

  it('shows a credit note with the invoice it credits and negative hours as sent', async () => {
    mockParams = { id: '52' };
    serve(
      issued({
        id: 52,
        kind: 'credit_note',
        number: 'CRN-2026-0001',
        credits: { id: 41, number: 'INV-2026-0001' },
        credit_reason: 'Wrong manager.',
        total: figures({ total_hours: '-8.50', work_hours: '-8.00', travel_hours: '-0.50' }),
      }),
    );
    await render(<InvoiceDetailScreen />);
    expect(await screen.findByTestId('invoice-status')).toHaveTextContent('Credit note');
    expect(screen.getByTestId('credits')).toHaveTextContent('Credits INV-2026-0001');
    expect(screen.getByTestId('invoice-total')).toHaveTextContent(/Total -8\.50 h/);
    await fireEvent.press(screen.getByTestId('open-original'));
    expect(mockPush).toHaveBeenCalledWith('/admin/invoicing/invoices/41');
  });

  it('says so when a draft has no lines yet', async () => {
    serve(invoice({ jobs: [], total: figures({ session_count: 0, total_hours: '0.00' }) }));
    await render(<InvoiceDetailScreen />);
    expect(await screen.findByTestId('invoice-no-lines')).toBeTruthy();
  });

  it('shows a null Client Manager as "No Client Manager"', async () => {
    serve(invoice({ client_manager: null }));
    await render(<InvoiceDetailScreen />);
    expect(await screen.findByTestId('invoice-client')).toHaveTextContent(
      'Acme Construction · No Client Manager',
    );
  });
});

describe('draft actions', () => {
  beforeEach(() => {
    mockParams = { id: '41' };
  });

  it('gives an Admin Refresh and Discard on a draft, and a Manager nothing', async () => {
    serve(invoice());
    const { unmount } = await render(<InvoiceDetailScreen />);
    expect(await screen.findByTestId('draft-refresh')).toBeTruthy();
    expect(screen.getByTestId('draft-discard')).toBeTruthy();
    await unmount();

    mockUser = makeUser('manager');
    await render(<InvoiceDetailScreen />);
    await screen.findByTestId('invoice-header');
    expect(screen.queryByTestId('draft-refresh')).toBeNull();
    expect(screen.queryByTestId('draft-discard')).toBeNull();
  });

  it('offers no draft actions on an issued invoice', async () => {
    serve(issued());
    await render(<InvoiceDetailScreen />);
    await screen.findByTestId('invoice-header');
    expect(screen.queryByTestId('draft-refresh')).toBeNull();
  });

  it('refreshes the draft in place', async () => {
    serve(invoice(), {
      '/invoicing/invoices/41/refresh/': invoice({ total: figures({ total_hours: '9.00' }) }),
    });
    await render(<InvoiceDetailScreen />);
    await fireEvent.press(await screen.findByTestId('draft-refresh'));
    await waitFor(() =>
      expect(sent('/invoicing/invoices/41/refresh/')![1]).toMatchObject({ method: 'POST' }),
    );
  });

  it('discards after a confirmation, then returns to the period', async () => {
    serve(invoice());
    await render(<InvoiceDetailScreen />);
    await fireEvent.press(await screen.findByTestId('draft-discard'));

    expect(alertSpy.mock.calls[0]![0]).toBe('Discard this draft?');
    await waitFor(() => expect(sent('/invoicing/invoices/41/')).toBeTruthy());
    await waitFor(() =>
      expect(mockRequest).toHaveBeenCalledWith(
        '/invoicing/invoices/41/',
        expect.objectContaining({ method: 'DELETE' }),
      ),
    );
    await waitFor(() =>
      expect(mockReplace).toHaveBeenCalledWith('/admin/invoicing/periods/2026-11-22'),
    );
  });

  it('does not discard when the confirmation is cancelled', async () => {
    alertSpy.mockImplementation((_t, _m, buttons) => buttons?.[0]?.onPress?.());
    serve(invoice());
    await render(<InvoiceDetailScreen />);
    await fireEvent.press(await screen.findByTestId('draft-discard'));
    expect(
      mockRequest.mock.calls.some(
        ([, options]) => (options as { method?: string })?.method === 'DELETE',
      ),
    ).toBe(false);
  });

  it('shows the server’s refusal, and disables the actions offline', async () => {
    serve(invoice(), {
      '/invoicing/invoices/41/refresh/': new ApiError(409, 'invoice_not_draft', 'raw'),
    });
    await render(<InvoiceDetailScreen />);
    await fireEvent.press(await screen.findByTestId('draft-refresh'));
    expect(await screen.findByTestId('invoice-error')).toHaveTextContent(
      'Only a draft invoice can be changed this way. Refresh to see its current state.',
    );
  });

  it('is disabled offline', async () => {
    mockOnline = false;
    serve(invoice());
    await render(<InvoiceDetailScreen />);
    expect(await screen.findByTestId('draft-refresh')).toBeDisabled();
    expect(screen.getByTestId('draft-discard')).toBeDisabled();
    expect(screen.getByTestId('invoicing-offline')).toBeTruthy();
  });

  it('shows a load error in plain language', async () => {
    mockRequest.mockRejectedValue(new ApiError(409, 'invoice_not_draft', 'raw'));
    await render(<InvoiceDetailScreen />);
    expect(
      await screen.findByText(
        'Only a draft invoice can be changed this way. Refresh to see its current state.',
      ),
    ).toBeTruthy();
  });
});
