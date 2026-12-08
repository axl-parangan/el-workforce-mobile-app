/**
 * Payroll, Invoicing and Reports: placeholders never show invented figures,
 * and Reports shows only counts returned by existing endpoints.
 */
import { render, screen, waitFor } from '@testing-library/react-native';

import type { CurrentUser } from '@/features/auth/schemas';
import { makeUser } from '@/test-utils/fixtures';
import { renderWithQuery } from '@/test-utils/render';

import { InvoicingScreen } from './invoicing/screens/invoicing-screen';
import { PayrollScreen } from './payroll/screens/payroll-screen';
import { ReportsScreen } from './reports/screens/reports-screen';

let mockUser: CurrentUser;
const mockStaff = jest.fn();
const mockRejected = jest.fn();
const mockJobs = jest.fn();

jest.mock('@/features/auth/auth-provider', () => ({ useAuth: () => ({ user: mockUser }) }));
jest.mock('@/features/timekeeping/api', () => ({
  listStaffSessions: (...args: unknown[]) => mockStaff(...args),
  listRejectedEvents: (...args: unknown[]) => mockRejected(...args),
}));
jest.mock('@/features/jobs/api', () => ({
  listJobs: (...args: unknown[]) => mockJobs(...args),
}));

function allText() {
  return screen.toJSON() ? JSON.stringify(screen.toJSON()) : '';
}

it('Payroll shows its structure without any pay figures', async () => {
  await render(<PayrollScreen />);

  expect(screen.getByText('Current period')).toBeTruthy();
  expect(screen.getByText('Not yet available')).toBeTruthy();
  expect(screen.getByLabelText('Gross: not available')).toBeTruthy();
  expect(screen.getByLabelText('Net: not available')).toBeTruthy();
  expect(screen.getByText('No pay periods yet')).toBeTruthy();
  expect(allText()).not.toMatch(/\$\d|\d+\.\d h|Paid [A-Z][a-z]{2} \d/);
  expect(screen.queryByRole('button')).toBeNull(); // nothing pretends to work
});

it('Invoicing is clearly not available and invents nothing', async () => {
  await render(<InvoicingScreen />);

  expect(screen.getByText('Coming soon')).toBeTruthy();
  expect(screen.getByText('No invoices')).toBeTruthy();
  expect(screen.getByTestId('invoicing-balance')).toHaveTextContent('—');
  expect(allText()).not.toMatch(/INV-|\$\d/);
  expect(screen.queryByRole('button')).toBeNull();
});

describe('Reports', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockStaff.mockImplementation(async (kind: string, params: { session_status?: string }) => ({
      count: kind === 'needs_review' ? 4 : params.session_status === 'open' ? 7 : 0,
      results: [],
    }));
    mockRejected.mockResolvedValue({ count: 2, results: [] });
    mockJobs.mockResolvedValue({ count: 3, results: [] });
  });

  it('shows real counts from existing endpoints, and placeholders for trends', async () => {
    mockUser = makeUser('manager');
    await renderWithQuery(<ReportsScreen />);

    await waitFor(() =>
      expect(screen.getByTestId('stat-clocked-in')).toHaveTextContent('7Clocked in now'),
    );
    expect(screen.getByTestId('stat-needs-review')).toHaveTextContent('4Needs review');
    expect(screen.getByTestId('stat-refused')).toHaveTextContent('2Refused punches');
    expect(screen.getByTestId('stat-active-jobs')).toHaveTextContent('3Active jobs');
    expect(mockStaff).toHaveBeenCalledWith('all', { session_status: 'open', page_size: 1 });
    // Needs review counts sessions that block payroll, not only the old pending queue.
    expect(mockStaff).toHaveBeenCalledWith('needs_review', { page_size: 1 });
    expect(mockStaff).not.toHaveBeenCalledWith('exceptions', expect.anything());
    expect(mockJobs).toHaveBeenCalledWith({ status: 'active', page_size: 1 });
    expect(screen.getByTestId('reports-hours-chart')).toHaveTextContent(/Coming soon/);
  });

  it('is refused to roles without company-wide attendance, without calling the API', async () => {
    mockUser = makeUser('leadhand');
    await renderWithQuery(<ReportsScreen />);

    expect(screen.getByText('Reports are available to Managers and Admins.')).toBeTruthy();
    expect(mockStaff).not.toHaveBeenCalled();
    expect(mockRejected).not.toHaveBeenCalled();
  });
});
