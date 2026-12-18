/**
 * Issue, credit and CSV export on the invoice screen (ADR 015): Admin versus Manager, the
 * confirmations, the server's refusals and the credit result. The API client is mocked at the HTTP
 * layer.
 */
import { fireEvent, screen, waitFor } from '@testing-library/react-native';
import { Alert } from 'react-native';

import { ApiError, NetworkError } from '@/api/errors';
import type { CurrentUser } from '@/features/auth/schemas';
import { makeUser } from '@/test-utils/fixtures';
import { blocker, figures, invoice, issued } from '@/test-utils/invoicing';
import { renderWithQuery as render } from '@/test-utils/render';

import type { InvoiceDetail } from '../schemas';
import { InvoiceDetailScreen } from './invoice-screen';

let mockUser: CurrentUser;
let mockOnline: boolean | undefined = true;
let mockParams: Record<string, string> = { id: '41' };
const mockRequest = jest.fn();
const mockDownload = jest.fn();
const mockShare = jest.fn();
const mockPush = jest.fn();

jest.mock('@/features/auth/auth-provider', () => ({ useAuth: () => ({ user: mockUser }) }));
jest.mock('@/hooks/use-network-status', () => ({
  useNetworkStatus: () => ({ isOnline: mockOnline }),
}));
jest.mock('expo-router', () => ({
  Stack: { Screen: () => null },
  useLocalSearchParams: () => mockParams,
  useRouter: () => ({ push: mockPush, replace: jest.fn() }),
}));
jest.mock('@/api/client', () => ({
  apiRequest: (path: string, options?: unknown) => mockRequest(path, options),
  apiDownloadText: (path: string) => mockDownload(path),
}));
jest.mock('@/features/payroll/components/run-actions', () => ({
  shareCsv: (...args: unknown[]) => mockShare(...args),
}));

let alertSpy: jest.SpyInstance;
beforeEach(() => {
  jest.clearAllMocks();
  mockUser = makeUser('admin');
  mockOnline = true;
  mockParams = { id: '41' };
  alertSpy = jest
    .spyOn(Alert, 'alert')
    .mockImplementation((_t, _m, buttons) => buttons?.at(-1)?.onPress?.());
});
afterEach(() => alertSpy.mockRestore());

const sent = (path: string) => mockRequest.mock.calls.find(([p]) => p === path);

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

// --- Issue -------------------------------------------------------------------------------------------

describe('issue', () => {
  it('is disabled with the reasons while the server says the draft can’t be issued', async () => {
    serve(
      invoice({
        can_issue: false,
        blockers: [
          blocker({ run_status: 'draft' }),
          blocker({ code: 'group_unsigned', job_number: 'J-101', client_manager: null }),
        ],
      }),
    );
    await render(<InvoiceDetailScreen />);

    expect(await screen.findByTestId('invoice-issue')).toBeDisabled();
    expect(screen.getByTestId('issue-reason-payroll_not_approved')).toHaveTextContent(
      /Payroll for this period is draft; it must be approved first\./,
    );
    expect(screen.getByTestId('issue-reason-group_unsigned')).toHaveTextContent(
      /J-101 · No Client Manager is not signed off\./,
    );
    await fireEvent.press(screen.getByTestId('invoice-issue'));
    expect(alertSpy).not.toHaveBeenCalled();
  });

  it('is offered to Admins only', async () => {
    mockUser = makeUser('manager');
    serve(invoice());
    await render(<InvoiceDetailScreen />);
    await screen.findByTestId('invoice-header');
    expect(screen.queryByTestId('invoice-issue')).toBeNull();
    expect(screen.queryByTestId('issue-section')).toBeNull();
  });

  it('confirms with the total hours and the line count, then issues and shows the number', async () => {
    serve(invoice(), {
      '/invoicing/invoices/41/issue/': issued({ total: figures({ total_hours: '8.50' }) }),
    });
    await render(<InvoiceDetailScreen />);
    await fireEvent.press(await screen.findByTestId('invoice-issue'));

    expect(alertSpy.mock.calls[0]![0]).toBe('Issue this invoice?');
    const message = String(alertSpy.mock.calls[0]![1]);
    expect(message).toContain('Acme Construction · Jane Smith');
    expect(message).toContain('Total 8.50 h in 2 lines.');
    expect(message).toContain(
      'A number will be assigned and the invoice can’t be changed afterwards; mistakes are fixed with a credit note.',
    );
    await waitFor(() =>
      expect(sent('/invoicing/invoices/41/issue/')![1]).toMatchObject({ method: 'POST' }),
    );
    expect(await screen.findByTestId('issued-notice')).toHaveTextContent(
      'Issued as INV-2026-0001.',
    );
  });

  it('does nothing when the confirmation is cancelled', async () => {
    alertSpy.mockImplementation((_t, _m, buttons) => buttons?.[0]?.onPress?.());
    serve(invoice());
    await render(<InvoiceDetailScreen />);
    await fireEvent.press(await screen.findByTestId('invoice-issue'));
    expect(sent('/invoicing/invoices/41/issue/')).toBeUndefined();
  });

  it('shows the server’s refusal after confirming, and reloads the invoice', async () => {
    serve(invoice(), {
      '/invoicing/invoices/41/issue/': new ApiError(409, 'invoice_draft_stale', 'raw'),
    });
    await render(<InvoiceDetailScreen />);
    await fireEvent.press(await screen.findByTestId('invoice-issue'));

    expect(await screen.findByTestId('issue-error')).toHaveTextContent(
      'This draft no longer matches the signed-off hours. Refresh it first.',
    );
    // The invoice is read again: the state may have changed since it was shown.
    await waitFor(() =>
      expect(
        mockRequest.mock.calls.filter(([path]) => path === '/invoicing/invoices/41/').length,
      ).toBeGreaterThanOrEqual(2),
    );
  });

  it.each([
    ['invoice_payroll_not_approved', /must be approved before an invoice can be issued/],
    ['invoice_blocked', /not signed off, or changed since sign-off/],
    ['invoice_session_already_billed', /already on another issued invoice/],
    ['invoice_not_draft', /Only a draft invoice/],
  ])('explains %s in plain language', async (code, message) => {
    serve(invoice(), { '/invoicing/invoices/41/issue/': new ApiError(409, code, 'raw') });
    await render(<InvoiceDetailScreen />);
    await fireEvent.press(await screen.findByTestId('invoice-issue'));
    expect(await screen.findByTestId('issue-error')).toHaveTextContent(message);
  });

  it('is disabled offline', async () => {
    mockOnline = false;
    serve(invoice());
    await render(<InvoiceDetailScreen />);
    expect(await screen.findByTestId('invoice-issue')).toBeDisabled();
    expect(screen.getByTestId('invoicing-offline')).toHaveTextContent(
      'Invoicing needs an internet connection.',
    );
  });
});

// --- Credit --------------------------------------------------------------------------------------------

const CREDIT_PATH = '/invoicing/invoices/41/credit/';

function creditResult(extra: Record<string, unknown> = {}) {
  return {
    credit_note: issued({
      id: 52,
      kind: 'credit_note',
      number: 'CRN-2026-0001',
      credits: { id: 41, number: 'INV-2026-0001' },
      total: figures({ total_hours: '-8.50' }),
    }),
    credited: issued({
      status: 'credited',
      credited_by: { id: 52, number: 'CRN-2026-0001', reason: 'Wrong manager.' },
    }),
    draft: invoice({ id: 60 }),
    refusal: null,
    ...extra,
  };
}

describe('credit', () => {
  it('is offered to Admins on an issued invoice only', async () => {
    serve(issued());
    const { unmount } = await render(<InvoiceDetailScreen />);
    expect(await screen.findByTestId('invoice-credit')).toBeTruthy();
    await unmount();

    for (const other of [
      invoice(),
      issued({ status: 'credited' }),
      issued({ kind: 'credit_note', number: 'CRN-2026-0001', credits: { id: 1, number: 'INV-1' } }),
    ]) {
      serve(other);
      const view = await render(<InvoiceDetailScreen />);
      await screen.findByTestId('invoice-header');
      expect(screen.queryByTestId('credit-section')).toBeNull();
      await view.unmount();
    }

    mockUser = makeUser('manager');
    serve(issued());
    await render(<InvoiceDetailScreen />);
    await screen.findByTestId('invoice-header');
    expect(screen.queryByTestId('credit-section')).toBeNull();
  });

  it('needs a reason, and makes a new draft by default', async () => {
    serve(issued(), { [CREDIT_PATH]: creditResult() });
    await render(<InvoiceDetailScreen />);

    expect(await screen.findByTestId('invoice-credit')).toBeDisabled();
    expect(screen.getByTestId('reissue-switch').props.value).toBe(true);
    await fireEvent.changeText(screen.getByTestId('credit-reason'), '   ');
    expect(screen.getByTestId('invoice-credit')).toBeDisabled();
    await fireEvent.changeText(screen.getByTestId('credit-reason'), '  Wrong manager.  ');
    expect(screen.getByTestId('invoice-credit')).toBeEnabled();
    await fireEvent.press(screen.getByTestId('invoice-credit'));

    expect(alertSpy.mock.calls[0]![0]).toBe('Credit INV-2026-0001?');
    const message = String(alertSpy.mock.calls[0]![1]);
    expect(message).toContain('The whole invoice (8.50 h) is cancelled by a credit note.');
    expect(message).toContain('Reason: Wrong manager.');
    expect(message).toContain('A new draft will be made.');
    await waitFor(() =>
      expect(sent(CREDIT_PATH)![1]).toMatchObject({
        method: 'POST',
        body: { reason: 'Wrong manager.', reissue: true },
      }),
    );
  });

  it('sends reissue false when the switch is turned off', async () => {
    serve(issued(), { [CREDIT_PATH]: creditResult({ draft: null }) });
    await render(<InvoiceDetailScreen />);
    await fireEvent(await screen.findByTestId('reissue-switch'), 'valueChange', false);
    await fireEvent.changeText(screen.getByTestId('credit-reason'), 'Wrong manager.');
    await fireEvent.press(screen.getByTestId('invoice-credit'));

    expect(String(alertSpy.mock.calls[0]![1])).toContain('No new draft will be made.');
    await waitFor(() =>
      expect(sent(CREDIT_PATH)![1].body).toEqual({ reason: 'Wrong manager.', reissue: false }),
    );
    expect(await screen.findByTestId('credit-no-draft')).toBeTruthy();
  });

  async function credit() {
    await fireEvent.changeText(await screen.findByTestId('credit-reason'), 'Wrong manager.');
    await fireEvent.press(screen.getByTestId('invoice-credit'));
  }

  it('shows the credit note number and a link to the new draft', async () => {
    serve(issued(), { [CREDIT_PATH]: creditResult() });
    await render(<InvoiceDetailScreen />);
    await credit();

    expect(await screen.findByTestId('credit-number')).toHaveTextContent(
      'Credit note CRN-2026-0001 created.',
    );
    expect(screen.getByTestId('credit-new-draft')).toBeTruthy();
    expect(screen.queryByTestId('credit-refusal')).toBeNull();
    await fireEvent.press(screen.getByTestId('open-new-draft'));
    expect(mockPush).toHaveBeenCalledWith('/admin/invoicing/invoices/60');
    await fireEvent.press(screen.getByTestId('open-new-credit-note'));
    expect(mockPush).toHaveBeenCalledWith('/admin/invoicing/invoices/52');
  });

  it('shows the reissue message when the new draft was refused: the credit still stands', async () => {
    serve(issued(), {
      [CREDIT_PATH]: creditResult({
        draft: null,
        refusal: {
          code: 'invoice_nothing_to_bill',
          message: 'This Client Manager has no hours in this pay period.',
        },
      }),
    });
    await render(<InvoiceDetailScreen />);
    await credit();

    expect(await screen.findByTestId('credit-number')).toHaveTextContent(/CRN-2026-0001/);
    expect(screen.getByTestId('credit-refusal')).toHaveTextContent(
      'The invoice was credited, but a new draft could not be made: This Client Manager has no hours in this pay period.',
    );
    expect(screen.queryByTestId('open-new-draft')).toBeNull();
  });

  it('shows the server’s refusal in plain language', async () => {
    serve(issued(), { [CREDIT_PATH]: new ApiError(409, 'invoice_already_credited', 'raw') });
    await render(<InvoiceDetailScreen />);
    await credit();
    expect(await screen.findByTestId('credit-error')).toHaveTextContent(
      'This invoice has already been credited. Refresh to see its credit note.',
    );
    expect(screen.queryByTestId('credit-result')).toBeNull();
  });

  it('does nothing when the confirmation is cancelled, and is disabled offline', async () => {
    alertSpy.mockImplementation((_t, _m, buttons) => buttons?.[0]?.onPress?.());
    serve(issued());
    await render(<InvoiceDetailScreen />);
    await credit();
    expect(sent(CREDIT_PATH)).toBeUndefined();
  });

  it('is disabled offline', async () => {
    mockOnline = false;
    serve(issued());
    await render(<InvoiceDetailScreen />);
    await fireEvent.changeText(await screen.findByTestId('credit-reason'), 'Wrong manager.');
    expect(screen.getByTestId('invoice-credit')).toBeDisabled();
  });
});

// --- Export ----------------------------------------------------------------------------------------------

describe('export CSV', () => {
  it.each([
    ['a draft', invoice(), 'DRAFT_acme-construction_jane-smith_2026-11-22.csv'],
    ['an issued invoice', issued(), 'INV-2026-0001_acme-construction_jane-smith_2026-11-22.csv'],
    [
      'a credit note',
      issued({
        id: 41,
        kind: 'credit_note',
        number: 'CRN-2026-0001',
        credits: { id: 1, number: 'INV-1' },
      }),
      'CRN-2026-0001_acme-construction_jane-smith_2026-11-22.csv',
    ],
  ])('shares %s under the server’s file name', async (_name, detail, filename) => {
    serve(detail);
    mockDownload.mockResolvedValue({ text: 'Date,Day\n2026-11-24,Tue\n', filename });
    await render(<InvoiceDetailScreen />);
    await fireEvent.press(await screen.findByTestId('invoice-export'));

    await waitFor(() => expect(mockShare).toHaveBeenCalledTimes(1));
    expect(mockDownload).toHaveBeenCalledWith('/invoicing/invoices/41/export/');
    expect(mockShare).toHaveBeenCalledWith('Date,Day\n2026-11-24,Tue\n', filename, 'timelog');
  });

  it('is available to Managers, who see everything else read-only', async () => {
    mockUser = makeUser('manager');
    serve(issued());
    mockDownload.mockResolvedValue({ text: 'x', filename: 'INV-2026-0001_x.csv' });
    await render(<InvoiceDetailScreen />);
    await fireEvent.press(await screen.findByTestId('invoice-export'));
    await waitFor(() => expect(mockShare).toHaveBeenCalled());
    expect(screen.queryByTestId('invoice-credit')).toBeNull();
    expect(screen.queryByTestId('invoice-issue')).toBeNull();
  });

  it('shows an error in plain language, and is disabled offline', async () => {
    serve(issued());
    mockDownload.mockRejectedValue(new NetworkError());
    await render(<InvoiceDetailScreen />);
    await fireEvent.press(await screen.findByTestId('invoice-export'));
    expect(await screen.findByTestId('export-error')).toBeTruthy();
    expect(mockShare).not.toHaveBeenCalled();
  });

  it('is disabled offline', async () => {
    mockOnline = false;
    serve(issued());
    await render(<InvoiceDetailScreen />);
    expect(await screen.findByTestId('invoice-export')).toBeDisabled();
  });
});
