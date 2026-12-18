import { fireEvent, render, screen } from '@testing-library/react-native';

import type { CurrentUser } from '@/features/auth/schemas';
import { makeUser } from '@/test-utils/fixtures';

import { dashboardItems } from './menu';
import { DashboardScreen } from './screens/dashboard-screen';

let mockUser: CurrentUser | null;
const mockPush = jest.fn();

jest.mock('@/features/auth/auth-provider', () => ({ useAuth: () => ({ user: mockUser }) }));
jest.mock('expo-router', () => ({ useRouter: () => ({ push: mockPush }) }));
jest.mock('@/features/timekeeping/components/sync-status', () => ({
  SyncStatus: () => null,
}));

const keys = (user: CurrentUser | null) => dashboardItems(user).map((item) => item.key);

describe('dashboardItems (from server capabilities only)', () => {
  it('gives Employees their own sections and nothing company-wide', () => {
    expect(keys(makeUser('worker'))).toEqual(['time', 'jobs', 'account']);
  });

  it('gives LeadHands Team and Attendance, but no company-wide reports or invoicing', () => {
    expect(keys(makeUser('leadhand'))).toEqual(['time', 'jobs', 'team', 'attendance', 'account']);
  });

  it.each(['manager', 'admin'] as const)('gives %s the full operational dashboard', (role) => {
    expect(keys(makeUser(role))).toEqual([
      'time',
      'jobs',
      'payroll',
      'invoicing',
      'reports',
      'team',
      'clients',
      'attendance',
      'account',
    ]);
  });

  it('shows Clients only with clients.manage, never from clients.view alone', () => {
    expect(keys(makeUser('leadhand'))).not.toContain('clients');
    expect(makeUser('leadhand').capabilities).toContain('clients.view');
    expect(keys(makeUser('worker'))).not.toContain('clients');
    expect(keys(makeUser('leadhand', { capabilities: ['clients.manage'] }))).toEqual([
      'clients',
      'account',
    ]);
  });

  it('never infers access from the role name', () => {
    expect(keys(makeUser('admin', { capabilities: [] }))).toEqual(['account']);
    expect(keys(null)).toEqual([]);
  });

  it('marks no dashboard item as coming soon now that invoicing exists', () => {
    const soon = dashboardItems(makeUser('manager'))
      .filter((item) => item.comingSoon)
      .map((item) => item.key);
    expect(soon).toEqual([]);
  });

  it('shows Invoicing only with invoicing.view', () => {
    expect(keys(makeUser('worker'))).not.toContain('invoicing');
    expect(keys(makeUser('leadhand'))).not.toContain('invoicing');
    expect(keys(makeUser('manager'))).toContain('invoicing');
    expect(keys(makeUser('admin'))).toContain('invoicing');
    expect(keys(makeUser('leadhand', { capabilities: ['invoicing.view'] }))).toEqual([
      'invoicing',
      'account',
    ]);
    // Company-wide attendance access alone no longer shows it.
    expect(keys(makeUser('manager', { capabilities: ['attendance.view_any'] }))).not.toContain(
      'invoicing',
    );
  });

  it('shows Payroll only with payroll.manage', () => {
    expect(keys(makeUser('worker'))).not.toContain('payroll');
    expect(keys(makeUser('leadhand'))).not.toContain('payroll');
    expect(keys(makeUser('manager'))).toContain('payroll');
    expect(keys(makeUser('leadhand', { capabilities: ['payroll.manage'] }))).toEqual([
      'payroll',
      'account',
    ]);
    expect(keys(makeUser('manager', { capabilities: ['attendance.view_own'] }))).not.toContain(
      'payroll',
    );
  });
});

describe('DashboardScreen', () => {
  beforeEach(() => mockPush.mockClear());

  it('shows the brand, the role’s menu, and opens sections in the role group', async () => {
    mockUser = makeUser('leadhand');
    await render(<DashboardScreen />);

    expect(screen.getByLabelText('EL WorkForce')).toBeTruthy();
    expect(screen.getByText('Time Log')).toBeTruthy();
    expect(screen.getByText('Team')).toBeTruthy();
    expect(screen.queryByText('Reports')).toBeNull();
    expect(screen.queryByText('Invoicing')).toBeNull();
    expect(screen.queryByText('Payroll')).toBeNull(); // no payroll.manage
    expect(screen.queryByLabelText('Payroll, coming soon')).toBeNull();

    await fireEvent.press(screen.getByTestId('menu-time'));
    expect(mockPush).toHaveBeenLastCalledWith('/leadhand/time');
    await fireEvent.press(screen.getByTestId('menu-attendance'));
    expect(mockPush).toHaveBeenLastCalledWith('/leadhand/attendance');
  });

  it('hides Team and Attendance from Employees', async () => {
    mockUser = makeUser('worker');
    await render(<DashboardScreen />);

    expect(screen.queryByTestId('menu-team')).toBeNull();
    expect(screen.queryByTestId('menu-attendance')).toBeNull();
    await fireEvent.press(screen.getByTestId('menu-jobs'));
    expect(mockPush).toHaveBeenLastCalledWith('/worker/jobs');
  });

  it('gives Admins the full dashboard in their own group', async () => {
    mockUser = makeUser('admin');
    await render(<DashboardScreen />);

    await fireEvent.press(screen.getByTestId('menu-reports'));
    expect(mockPush).toHaveBeenLastCalledWith('/admin/reports');
    await fireEvent.press(screen.getByTestId('menu-clients'));
    expect(mockPush).toHaveBeenLastCalledWith('/admin/clients');
    expect(screen.getByText('Demo admin · Admin')).toBeTruthy();
  });
});
