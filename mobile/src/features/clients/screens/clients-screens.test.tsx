import { fireEvent, screen, waitFor } from '@testing-library/react-native';

import { ApiError } from '@/api/errors';
import type { CurrentUser } from '@/features/auth/schemas';
import { makeUser } from '@/test-utils/fixtures';
import { renderWithQuery as render } from '@/test-utils/render';

import type { Client, ClientDetail, ClientManager } from '../schemas';
import { ClientDetailScreen } from './client-detail-screen';
import { NewClientScreen } from './client-form-screen';
import { EditClientManagerScreen, NewClientManagerScreen } from './client-manager-form-screen';
import { ClientsListScreen } from './clients-list-screen';

let mockUser: CurrentUser;
let mockParams: Record<string, string> = { id: '3' };
let mockClients: Client[] = [];
let mockClient: ClientDetail;
const mockPush = jest.fn();
const mockReplace = jest.fn();
const mockBack = jest.fn();
const mockCreateClient = jest.fn();
const mockCreateManager = jest.fn();
const mockUpdateManager = jest.fn();

jest.mock('@/features/auth/auth-provider', () => ({ useAuth: () => ({ user: mockUser }) }));
jest.mock('expo-router', () => ({
  Stack: { Screen: () => null },
  useLocalSearchParams: () => mockParams,
  useRouter: () => ({ push: mockPush, replace: mockReplace, back: mockBack }),
}));
jest.mock('../api', () => ({
  createClient: (input: unknown) => mockCreateClient(input),
  updateClient: jest.fn(),
  createClientManager: (clientId: number, input: unknown) => mockCreateManager(clientId, input),
  updateClientManager: (id: number, input: unknown) => mockUpdateManager(id, input),
}));
jest.mock('../hooks', () => ({
  clientKeys: { all: ['clients'] },
  useClientList: () => ({
    data: { count: mockClients.length, next: null, previous: null, results: mockClients },
    isPending: false,
    isSuccess: true,
    error: null,
  }),
  useClient: () => ({
    data: mockClient,
    isPending: false,
    isRefetching: false,
    error: null,
    refetch: jest.fn(),
  }),
}));

const STAMP = '2026-12-02T09:00:00-05:00';

function makeManager(overrides: Partial<ClientManager> = {}): ClientManager {
  return {
    id: 8,
    client_id: 3,
    name: 'Jane Smith',
    is_active: true,
    email: 'jane@acme.example',
    phone: '555-0100',
    created_at: STAMP,
    updated_at: STAMP,
    ...overrides,
  };
}

function makeClientDetail(managers: ClientManager[] = [makeManager()]): ClientDetail {
  return {
    id: 3,
    name: 'Acme Construction',
    is_active: true,
    uses_client_managers: true,
    active_client_manager_count: managers.filter((m) => m.is_active).length,
    created_at: STAMP,
    updated_at: STAMP,
    client_managers: managers,
  };
}

beforeEach(() => {
  mockUser = makeUser('manager');
  mockParams = { id: '3' };
  mockClient = makeClientDetail();
  mockClients = [];
  for (const mock of [
    mockPush,
    mockReplace,
    mockBack,
    mockCreateClient,
    mockCreateManager,
    mockUpdateManager,
  ]) {
    mock.mockReset();
  }
});

describe('access', () => {
  it.each(['leadhand', 'worker'] as const)('refuses %s, even with clients.view', async (role) => {
    mockUser = makeUser(role);
    await render(<ClientsListScreen />);
    expect(screen.getByText('Only Managers and Admins can manage clients.')).toBeTruthy();
    expect(screen.queryByTestId('new-client')).toBeNull();
  });
});

describe('ClientsListScreen', () => {
  it('lists clients with their Client Manager counts and opens one', async () => {
    mockClients = [
      { ...makeClientDetail(), client_managers: undefined } as unknown as Client,
      {
        id: 4,
        name: 'Other Holdings',
        is_active: false,
        uses_client_managers: false,
        active_client_manager_count: 0,
        created_at: STAMP,
        updated_at: STAMP,
      },
    ];
    await render(<ClientsListScreen />);

    expect(screen.getByText('1 active Client Manager')).toBeTruthy();
    expect(screen.getByText('No Client Managers')).toBeTruthy();
    expect(screen.getByTestId('client-4-inactive')).toBeTruthy();
    expect(screen.queryByTestId('client-3-inactive')).toBeNull();
    await fireEvent.press(screen.getByTestId('client-3'));
    expect(mockPush).toHaveBeenLastCalledWith('/manager/clients/3');
  });
});

describe('ClientDetailScreen', () => {
  it('shows active and inactive Client Managers with contact details', async () => {
    mockUser = makeUser('admin');
    mockClient = makeClientDetail([
      makeManager(),
      makeManager({ id: 9, name: 'Old Contact', is_active: false, email: '', phone: '' }),
    ]);
    await render(<ClientDetailScreen />);

    expect(screen.getByText('jane@acme.example · 555-0100')).toBeTruthy();
    expect(screen.getByText('No contact details')).toBeTruthy();
    expect(screen.getByTestId('inactive-client-managers')).toBeTruthy();
    await fireEvent.press(screen.getByTestId('client-manager-9'));
    expect(mockPush).toHaveBeenLastCalledWith('/admin/clients/3/managers/9');
    await fireEvent.press(screen.getByTestId('add-client-manager'));
    expect(mockPush).toHaveBeenLastCalledWith('/admin/clients/3/managers/new');
  });
});

describe('NewClientScreen', () => {
  it('creates a client and opens it', async () => {
    mockCreateClient.mockResolvedValue(makeClientDetail([]));
    await render(<NewClientScreen />);

    await fireEvent.changeText(screen.getByTestId('client-name'), '  Acme Construction ');
    await fireEvent.press(screen.getByText('Yes'));
    await fireEvent.press(screen.getByTestId('save-client'));

    expect(mockCreateClient).toHaveBeenCalledWith({
      name: 'Acme Construction',
      uses_client_managers: true,
      is_active: true,
    });
    await waitFor(() => expect(mockReplace).toHaveBeenCalledWith('/manager/clients/3'));
  });
});

describe('NewClientManagerScreen', () => {
  async function submitName(name: string) {
    await render(<NewClientManagerScreen />);
    await fireEvent.changeText(screen.getByTestId('client-manager-name'), name);
    await fireEvent.press(screen.getByTestId('save-client-manager'));
  }

  it('goes back after creating a new Client Manager', async () => {
    mockCreateManager.mockResolvedValue({ ...makeManager({ id: 10 }), reactivated: false });
    await submitName('Bob Brown');

    expect(mockCreateManager).toHaveBeenCalledWith(3, { name: 'Bob Brown', email: '', phone: '' });
    await waitFor(() => expect(mockBack).toHaveBeenCalled());
  });

  it('says when an inactive Client Manager was reactivated', async () => {
    mockCreateManager.mockResolvedValue({ ...makeManager(), reactivated: true });
    await submitName('jane smith');

    expect(await screen.findByTestId('reactivated')).toHaveTextContent(
      /Jane Smith was inactive and has been reactivated/,
    );
    expect(mockBack).not.toHaveBeenCalled();
  });

  it('explains a duplicate name and links to the existing Client Manager', async () => {
    mockCreateManager.mockRejectedValue(
      new ApiError(409, 'client_manager_name_taken', 'Taken.', {
        client_manager_id: 8,
        is_active: true,
      }),
    );
    await submitName('JANE SMITH');

    expect(await screen.findByTestId('name-taken')).toHaveTextContent(
      'Acme Construction already has a Client Manager with this name.',
    );
    await fireEvent.press(screen.getByTestId('open-existing'));
    expect(mockReplace).toHaveBeenCalledWith('/manager/clients/3/managers/8');
  });
});

describe('EditClientManagerScreen', () => {
  it('clears a contact detail with an explicit empty value', async () => {
    mockParams = { id: '3', managerId: '8' };
    mockUpdateManager.mockResolvedValue(makeManager({ email: '' }));
    await render(<EditClientManagerScreen />);

    expect(screen.getByText('Empty the email or phone to remove it.')).toBeTruthy();
    await fireEvent.changeText(screen.getByTestId('client-manager-email'), '');
    await fireEvent.press(screen.getByTestId('save-client-manager'));

    expect(mockUpdateManager).toHaveBeenCalledWith(8, { email: '' });
    await waitFor(() => expect(mockBack).toHaveBeenCalled());
  });

  it('can deactivate, and reports when nothing changed', async () => {
    mockParams = { id: '3', managerId: '8' };
    await render(<EditClientManagerScreen />);

    await fireEvent.press(screen.getByTestId('save-client-manager'));
    expect(screen.getByText('Nothing has changed.')).toBeTruthy();
    expect(mockUpdateManager).not.toHaveBeenCalled();

    mockUpdateManager.mockResolvedValue(makeManager({ is_active: false }));
    await fireEvent.press(screen.getByText('Inactive'));
    await fireEvent.press(screen.getByTestId('save-client-manager'));
    expect(mockUpdateManager).toHaveBeenCalledWith(8, { is_active: false });
  });

  it('shows a missing Client Manager clearly', async () => {
    mockParams = { id: '3', managerId: '99' };
    await render(<EditClientManagerScreen />);
    expect(screen.getByText('This Client Manager was not found.')).toBeTruthy();
  });
});
