/**
 * Admin settings → Users (ADR 016): the list, Add user, resend, reset, deactivate and reactivate,
 * the share-link result, every error message and offline. The API is mocked.
 */
import { fireEvent, screen, waitFor } from '@testing-library/react-native';
import { Alert } from 'react-native';

import { describeError } from '@/api/error-messages';
import { ApiError } from '@/api/errors';
import type { CurrentUser } from '@/features/auth/schemas';
import { ADMIN_SETTINGS_LABEL, dashboardItems } from '@/features/dashboard/menu';
import { makeUser } from '@/test-utils/fixtures';
import { renderWithQuery as render } from '@/test-utils/render';

import { AccountScreen } from '@/features/account/screens/account-screen';
import { issuedSchema, userSchema, type AdminUser, type IssuedInvite } from '../schemas';
import { AddUserScreen } from './add-user-screen';

let mockUser: CurrentUser;
let mockOnline: boolean | undefined = true;
let mockUsers: AdminUser[] = [];
const mockPush = jest.fn();
const mockBack = jest.fn();
const mockInvite = jest.fn();
const mockResend = jest.fn();
const mockReset = jest.fn();
const mockDeactivate = jest.fn();
const mockReactivate = jest.fn();
const mockShareText = jest.fn();
const mockListParams = jest.fn();

jest.mock('@/features/auth/auth-provider', () => ({
  useAuth: () => ({ user: mockUser, signOut: jest.fn() }),
}));
jest.mock('@/hooks/use-network-status', () => ({
  useNetworkStatus: () => ({ isOnline: mockOnline }),
}));
jest.mock('expo-router', () => ({
  Stack: { Screen: () => null },
  useRouter: () => ({ push: mockPush, back: mockBack }),
}));
jest.mock('@/offline/hooks', () => ({
  useOutboxCounts: () => ({ data: { unsynced: 0 }, isSuccess: true }),
}));
jest.mock('@/features/timekeeping/components/sync-status', () => ({ SyncStatus: () => null }));
jest.mock('@/lib/share', () => ({
  shareText: (...args: unknown[]) => mockShareText(...args),
  shareCsv: jest.fn(),
}));
jest.mock('../api', () => ({
  listUsers: (params: unknown) => {
    mockListParams(params);
    return Promise.resolve({ count: mockUsers.length, results: mockUsers });
  },
  listEmployeesWithoutLogin: () =>
    Promise.resolve({
      count: 1,
      results: [{ id: 31, name: 'Field Hand', employee_number: 'E-9' }],
    }),
  inviteUser: (input: unknown) => mockInvite(input),
  resendInvite: (id: number) => mockResend(id),
  sendPasswordReset: (id: number) => mockReset(id),
  deactivateUser: (id: number) => mockDeactivate(id),
  reactivateUser: (id: number) => mockReactivate(id),
}));

const user = (
  id: number,
  status: AdminUser['status'],
  extra: Partial<AdminUser> = {},
): AdminUser => ({
  id,
  name: `Person ${id}`,
  email: `p${id}@example.com`,
  role: 'worker',
  employee_id: id + 100,
  employee_number: null,
  status,
  last_invite_sent: null,
  last_login: null,
  ...extra,
});

const issued = (over: Partial<IssuedInvite> = {}): IssuedInvite => ({
  ...user(50, 'invited', { name: 'Nova Crew', email: 'nova@example.com' }),
  invite_url: 'https://workforce.example.com/account/set-password/abc123/',
  expires_at: '2026-12-29T10:15:00-05:00',
  email_sent: true,
  ...over,
});

let alertSpy: jest.SpyInstance;
beforeEach(() => {
  jest.clearAllMocks();
  mockUser = makeUser('admin');
  mockOnline = true;
  mockUsers = [
    user(1, 'invited'),
    user(2, 'invite_expired'),
    user(3, 'active'),
    user(4, 'deactivated'),
    user(5, 'active', { role: 'admin', name: 'Other Admin' }),
  ];
  mockInvite.mockResolvedValue(issued());
  mockResend.mockResolvedValue(issued());
  mockReset.mockResolvedValue(issued());
  mockDeactivate.mockResolvedValue(user(3, 'deactivated'));
  mockReactivate.mockResolvedValue(user(4, 'active'));
  mockShareText.mockResolvedValue(undefined);
  // Confirm every dialog by pressing its last button.
  alertSpy = jest
    .spyOn(Alert, 'alert')
    .mockImplementation((_t, _m, buttons) => buttons?.at(-1)?.onPress?.());
});
afterEach(() => alertSpy.mockRestore());

// --- The label -------------------------------------------------------------------------------

describe('Admin settings versus My Account', () => {
  const labelOf = (role: Parameters<typeof makeUser>[0]) =>
    dashboardItems(makeUser(role)).find((item) => item.key === 'account')?.label;

  it('is "Admin settings" for an Admin only', () => {
    expect(labelOf('admin')).toBe(ADMIN_SETTINGS_LABEL);
    expect(ADMIN_SETTINGS_LABEL).toBe('Admin settings');
    for (const role of ['manager', 'leadhand', 'worker'] as const) {
      expect(labelOf(role)).toBe('My Account');
    }
  });

  it('shows the Users section to an Admin and to nobody else', async () => {
    const view = await render(<AccountScreen />);
    expect(await screen.findByText('Users')).toBeTruthy();
    expect(screen.getByTestId('account-profile')).toBeTruthy(); // everything My Account has
    expect(screen.getByTestId('sign-out')).toBeTruthy();
    await view.unmount();
    for (const role of ['manager', 'leadhand', 'worker'] as const) {
      mockUser = makeUser(role);
      const other = await render(<AccountScreen />);
      expect(screen.queryByText('Users')).toBeNull();
      expect(screen.queryByTestId('add-user')).toBeNull();
      await other.unmount();
    }
  });
});

// --- The list ----------------------------------------------------------------------------------

describe('the user list', () => {
  it('shows a status badge for everyone and searches on the server', async () => {
    await render(<AccountScreen />);
    expect(await screen.findByTestId('user-status-1')).toHaveTextContent('Invited');
    expect(screen.getByTestId('user-status-2')).toHaveTextContent('Invite expired');
    expect(screen.getByTestId('user-status-3')).toHaveTextContent('Active');
    expect(screen.getByTestId('user-status-4')).toHaveTextContent('Deactivated');

    await fireEvent.changeText(screen.getByTestId('user-search'), '  olga ');
    await waitFor(() =>
      expect(mockListParams).toHaveBeenLastCalledWith({ search: 'olga', page_size: 100 }),
    );
  });

  it('offers each person only the actions that fit their status', async () => {
    await render(<AccountScreen />);
    const actions = async (id: number) => {
      await fireEvent.press(await screen.findByTestId(`user-${id}`));
      return ['resend', 'reset', 'deactivate', 'reactivate'].filter((a) =>
        screen.queryByTestId(`${a}-${id}`),
      );
    };
    expect(await actions(1)).toEqual(['resend', 'deactivate']);
    expect(await actions(2)).toEqual(['resend', 'deactivate']);
    expect(await actions(3)).toEqual(['reset', 'deactivate']);
    expect(await actions(4)).toEqual(['reactivate']);
    await fireEvent.press(screen.getByTestId('user-5'));
    expect(screen.getByText('Admin accounts are managed outside the app.')).toBeTruthy();
  });

  it('opens Add user', async () => {
    await render(<AccountScreen />);
    await fireEvent.press(await screen.findByTestId('add-user'));
    expect(mockPush).toHaveBeenCalledWith('/admin/users/new');
  });
});

// --- Resend, reset, deactivate, reactivate -------------------------------------------------------

describe('person actions', () => {
  it('resends an invite and shows the result with the share link', async () => {
    await render(<AccountScreen />);
    await fireEvent.press(await screen.findByTestId('user-1'));
    await fireEvent.press(screen.getByTestId('resend-1'));

    await waitFor(() => expect(mockResend).toHaveBeenCalledWith(1));
    expect(await screen.findByTestId('invite-sent')).toHaveTextContent(
      'Invite sent to nova@example.com',
    );
    await fireEvent.press(screen.getByTestId('share-invite-link'));
    expect(mockShareText).toHaveBeenCalledTimes(1);
    expect(mockShareText.mock.calls[0]![0]).toContain(
      'https://workforce.example.com/account/set-password/abc123/',
    );
  });

  it('sends a password reset after a confirmation', async () => {
    await render(<AccountScreen />);
    await fireEvent.press(await screen.findByTestId('user-3'));
    await fireEvent.press(screen.getByTestId('reset-3'));

    expect(alertSpy.mock.calls[0]![0]).toBe('Send a password reset to Person 3?');
    await waitFor(() => expect(mockReset).toHaveBeenCalledWith(3));
    expect(await screen.findByTestId('invite-sent')).toHaveTextContent(
      'Password reset link sent to nova@example.com',
    );
    expect(screen.getByTestId('share-invite-link')).toBeTruthy();
  });

  it('a reset whose email failed says to share the link', async () => {
    mockReset.mockResolvedValue(issued({ email_sent: false }));
    await render(<AccountScreen />);
    await fireEvent.press(await screen.findByTestId('user-3'));
    await fireEvent.press(screen.getByTestId('reset-3'));
    expect(await screen.findByTestId('invite-not-sent')).toHaveTextContent(
      'The email could not be sent. Share the link instead.',
    );
    expect(screen.queryByTestId('invite-sent')).toBeNull();
  });

  it('does nothing when the confirmation is cancelled', async () => {
    alertSpy.mockImplementation((_t, _m, buttons) => buttons?.[0]?.onPress?.());
    await render(<AccountScreen />);
    await fireEvent.press(await screen.findByTestId('user-3'));
    await fireEvent.press(screen.getByTestId('reset-3'));
    await fireEvent.press(screen.getByTestId('deactivate-3'));
    expect(mockReset).not.toHaveBeenCalled();
    expect(mockDeactivate).not.toHaveBeenCalled();
  });

  it('deactivates after a confirmation that says it signs them out everywhere', async () => {
    await render(<AccountScreen />);
    await fireEvent.press(await screen.findByTestId('user-3'));
    await fireEvent.press(screen.getByTestId('deactivate-3'));

    expect(alertSpy.mock.calls[0]![0]).toBe('Deactivate Person 3?');
    expect(alertSpy.mock.calls[0]![1]).toMatch(/signed out everywhere/);
    await waitFor(() => expect(mockDeactivate).toHaveBeenCalledWith(3));
  });

  it('reactivates after a confirmation', async () => {
    await render(<AccountScreen />);
    await fireEvent.press(await screen.findByTestId('user-4'));
    await fireEvent.press(screen.getByTestId('reactivate-4'));
    await waitFor(() => expect(mockReactivate).toHaveBeenCalledWith(4));
  });

  it('shows the server’s refusal in plain words', async () => {
    mockResend.mockRejectedValue(new ApiError(409, 'invite_not_resendable', 'raw'));
    await render(<AccountScreen />);
    await fireEvent.press(await screen.findByTestId('user-1'));
    await fireEvent.press(screen.getByTestId('resend-1'));
    expect(await screen.findByTestId('users-error')).toHaveTextContent(
      /already set a password, or is deactivated/,
    );
  });
});

// --- Add user ------------------------------------------------------------------------------------

describe('Add user', () => {
  const fillNew = async (role?: string) => {
    await fireEvent.changeText(screen.getByTestId('user-email'), 'nova@example.com');
    await fireEvent.changeText(screen.getByTestId('user-first-name'), 'Nova');
    await fireEvent.changeText(screen.getByTestId('user-last-name'), 'Crew');
    await fireEvent.changeText(screen.getByTestId('user-hourly-rate'), '24.50');
    if (role) await fireEvent.press(screen.getByText(role));
  };

  it.each([
    ['Manager', 'manager'],
    ['Crew Leader', 'leadhand'],
    ['Worker', 'worker'],
  ])('invites a %s', async (label, role) => {
    await render(<AddUserScreen />);
    await fillNew(label);
    await fireEvent.press(screen.getByTestId('add-user-save'));

    await waitFor(() =>
      expect(mockInvite).toHaveBeenCalledWith({
        email: 'nova@example.com',
        role,
        first_name: 'Nova',
        last_name: 'Crew',
        hourly_rate: '24.50',
      }),
    );
    expect(await screen.findByTestId('invite-sent')).toHaveTextContent(
      'Invite sent to nova@example.com',
    );
  });

  it('does not offer an Admin role', async () => {
    await render(<AddUserScreen />);
    expect(screen.queryByText('Admin')).toBeNull();
  });

  it('validates before sending', async () => {
    await render(<AddUserScreen />);
    await fireEvent.press(screen.getByTestId('add-user-save'));
    expect(screen.getByText('Enter an email address.')).toBeTruthy();
    expect(screen.getByText('Enter a first name.')).toBeTruthy();
    expect(screen.getByText('Enter an hourly rate.')).toBeTruthy();
    expect(mockInvite).not.toHaveBeenCalled();
  });

  it('invites an existing employee without a login', async () => {
    await render(<AddUserScreen />);
    await fireEvent.press(screen.getByText('Existing employee'));
    expect(screen.queryByTestId('user-hourly-rate')).toBeNull();
    await fireEvent.changeText(screen.getByTestId('user-email'), 'field@example.com');
    await fireEvent.press(screen.getByTestId('add-user-save'));
    expect(screen.getByTestId('employee-error')).toHaveTextContent('Choose an employee.');

    await fireEvent.press(await screen.findByTestId('employee-option-31'));
    expect(screen.getByTestId('employee-selected')).toHaveTextContent('Selected: Field Hand');
    await fireEvent.press(screen.getByTestId('add-user-save'));
    await waitFor(() =>
      expect(mockInvite).toHaveBeenCalledWith({
        email: 'field@example.com',
        role: 'worker',
        employee_id: 31,
      }),
    );
  });

  it('with email_sent true: "Invite sent", the link rules and a secondary Share button', async () => {
    await render(<AddUserScreen />);
    await fillNew();
    await fireEvent.press(screen.getByTestId('add-user-save'));

    expect(await screen.findByTestId('invite-sent')).toBeTruthy();
    expect(screen.queryByTestId('invite-not-sent')).toBeNull();
    const note = screen.getByTestId('invite-link-note');
    expect(note).toHaveTextContent(/can be used once/);
    expect(note).toHaveTextContent(/expires on .*Dec 29/);
    expect(note).toHaveTextContent(/Only send it to Nova Crew/);
    await fireEvent.press(screen.getByTestId('share-invite-link'));
    expect(mockShareText).toHaveBeenCalled();
    await fireEvent.press(screen.getByTestId('invite-done'));
    expect(mockBack).toHaveBeenCalled();
  });

  it('with email_sent false: says so, and Share is the main action', async () => {
    mockInvite.mockResolvedValue(issued({ email_sent: false }));
    await render(<AddUserScreen />);
    await fillNew();
    await fireEvent.press(screen.getByTestId('add-user-save'));

    expect(await screen.findByTestId('invite-not-sent')).toHaveTextContent(
      'The email could not be sent. Share the link instead.',
    );
    expect(screen.queryByTestId('invite-sent')).toBeNull();
    expect(screen.getByTestId('invite-link-note')).toHaveTextContent(/can be used once/);
    await fireEvent.press(screen.getByTestId('share-invite-link'));
    expect(mockShareText).toHaveBeenCalledTimes(1);
  });

  it('shows a refusal and keeps the form', async () => {
    mockInvite.mockRejectedValue(new ApiError(400, 'email_taken', 'raw'));
    await render(<AddUserScreen />);
    await fillNew();
    await fireEvent.press(screen.getByTestId('add-user-save'));
    expect(await screen.findByTestId('add-user-error')).toHaveTextContent(
      'An account with this email already exists.',
    );
    expect(screen.getByTestId('user-email').props.value).toBe('nova@example.com');
  });
});

// --- Every error code ----------------------------------------------------------------------------

describe('plain messages', () => {
  it.each([
    ['email_taken', 400, /account with this email already exists/],
    ['employee_has_account', 400, /already has an account/],
    ['role_not_assignable', 403, /can’t create accounts with that role/],
    ['invite_not_resendable', 409, /already set a password, or is deactivated/],
    ['password_reset_not_allowed', 409, /needs an active person who has already set a password/],
    ['account_management_forbidden', 403, /Only Admins/],
    ['role_not_manageable', 403, /can’t manage this kind of account/],
    ['cannot_manage_own_account', 403, /can’t change your own account/],
  ])('%s', (code, status, message) => {
    expect(describeError(new ApiError(status, code, 'raw'))).toMatch(message);
  });

  it('validation_error shows the server’s first field message', () => {
    const error = new ApiError(400, 'validation_error', 'Invalid input.', {
      email: ['Enter a valid email address.'],
    });
    expect(describeError(error)).toBe('email: Enter a valid email address.');
  });
});

// --- Offline ---------------------------------------------------------------------------------------

describe('offline', () => {
  it('disables every user action with the message, and the list reads as before', async () => {
    mockOnline = false;
    await render(<AccountScreen />);
    expect(await screen.findByTestId('users-offline')).toHaveTextContent(
      'Managing users needs an internet connection.',
    );
    expect(screen.getByTestId('add-user')).toBeDisabled();
    await fireEvent.press(await screen.findByTestId('user-3'));
    expect(screen.getByTestId('reset-3')).toBeDisabled();
    expect(screen.getByTestId('deactivate-3')).toBeDisabled();
  });

  it('disables saving on the Add user screen', async () => {
    mockOnline = false;
    await render(<AddUserScreen />);
    expect(screen.getByTestId('users-offline')).toBeTruthy();
    expect(screen.getByTestId('add-user-save')).toBeDisabled();
  });
});

// --- Schemas -------------------------------------------------------------------------------------

describe('schemas', () => {
  it('parse a user row and an invite answer', () => {
    const row = {
      id: 1,
      name: 'A',
      email: 'a@b.co',
      role: 'worker',
      employee_id: null,
      employee_number: null,
      status: 'invite_expired',
      last_invite_sent: null,
      last_login: null,
    };
    expect(userSchema.parse(row).status).toBe('invite_expired');
    const answer = issuedSchema.parse({
      ...row,
      invite_url: 'https://x/y/',
      expires_at: '2026-12-29T10:15:00-05:00',
      email_sent: false,
    });
    expect(answer.email_sent).toBe(false);
    expect(userSchema.safeParse({ ...row, status: 'other' }).success).toBe(false);
  });
});
