/**
 * "Change client" and the client history (ADR 012, Phase 2e). The API is mocked; the server's rules
 * are not re-implemented, so every refusal is shown as the server words it.
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react-native';

import { ApiError } from '@/api/errors';
import type { CurrentUser } from '@/features/auth/schemas';
import { makeJob, makeUser } from '@/test-utils/fixtures';
import { renderWithQuery } from '@/test-utils/render';

import type { Job, JobClientChange } from '../schemas';
import { ChangeClientScreen } from './change-client-screen';
import { ClientHistoryScreen } from './client-history-screen';

let mockUser: CurrentUser;
let mockJob: Job;
let mockOnline: boolean | undefined = true;
let mockChanges: JobClientChange[] = [];
const mockChange = jest.fn();
const mockBack = jest.fn();

jest.mock('@/features/auth/auth-provider', () => ({ useAuth: () => ({ user: mockUser }) }));
jest.mock('@/hooks/use-network-status', () => ({
  useNetworkStatus: () => ({ isOnline: mockOnline }),
}));
jest.mock('expo-router', () => ({
  Stack: { Screen: () => null },
  useLocalSearchParams: () => ({ id: '1' }),
  useRouter: () => ({ back: mockBack, push: jest.fn() }),
}));
jest.mock('../api', () => ({
  changeJobClient: (id: number, input: unknown) => mockChange(id, input),
}));
jest.mock('../hooks', () => ({
  jobKeys: {
    all: ['jobs'],
    clientChanges: (id: number) => ['jobs', 'client-changes', id],
  },
  useJob: () => ({
    data: { data: mockJob, fetchedAt: new Date().toISOString(), fromCache: false },
    isPending: false,
    error: null,
  }),
  useClientChanges: () => ({
    data: { results: mockChanges },
    isPending: false,
    isSuccess: true,
    isRefetching: false,
    error: null,
    refetch: jest.fn(),
  }),
}));
jest.mock('@/features/clients/hooks', () => ({
  useClientList: () => ({
    data: {
      results: [
        { id: 5, name: 'Acme Construction', uses_client_managers: true },
        { id: 6, name: 'Beta Builders', uses_client_managers: false },
      ],
    },
    isPending: false,
    isSuccess: true,
    error: null,
  }),
}));

const ACME = { id: 5, name: 'Acme Construction', uses_client_managers: true };
const pending = (overrides: Partial<Job> = {}) =>
  makeJob(
    {
      id: 1,
      client: null,
      client_pending: true,
      client_change_requires_reason: false,
      updated_at: '2026-11-01T08:00:00-04:00',
      ...overrides,
    },
    { manages_job: true },
  );

beforeEach(() => {
  jest.clearAllMocks();
  mockUser = makeUser('admin');
  mockOnline = true;
  mockJob = pending();
  mockChanges = [];
  mockChange.mockImplementation(async () => ({
    ...mockJob,
    updated_at: '2026-12-20T10:00:00-05:00',
  }));
});

const save = () => fireEvent.press(screen.getByTestId('change-client-save'));

describe('Managers and Admins', () => {
  it.each(['manager', 'admin'] as const)(
    '%s sets a client with an optional reason',
    async (role) => {
      mockUser = makeUser(role);
      await renderWithQuery(<ChangeClientScreen />);
      expect(screen.getByTestId('change-client-summary')).toHaveTextContent(
        'From No client yet to No client yet',
      );
      await fireEvent.press(screen.getByTestId('client-option-5'));
      expect(screen.getByTestId('change-client-summary')).toHaveTextContent(
        'From No client yet to Acme Construction',
      );
      expect(screen.getByTestId('reason-hint')).toHaveTextContent(/reason is optional/);
      await save();

      await waitFor(() =>
        expect(mockChange).toHaveBeenCalledWith(1, { kind: 'client', client_id: 5, reason: '' }),
      );
      await waitFor(() => expect(mockBack).toHaveBeenCalled());
    },
  );

  it('clears a client ("No client yet") and shows the summary', async () => {
    mockJob = pending({ client: ACME, client_pending: false });
    await renderWithQuery(<ChangeClientScreen />);
    expect(screen.getByTestId('change-client-current')).toHaveTextContent('Now: Acme Construction');
    await fireEvent.press(screen.getByTestId('client-option-none'));
    expect(screen.getByTestId('change-client-summary')).toHaveTextContent(
      'From Acme Construction to No client yet',
    );
    await fireEvent.changeText(screen.getByTestId('change-client-reason'), '  Contract ended. ');
    await save();
    await waitFor(() =>
      expect(mockChange).toHaveBeenCalledWith(1, {
        kind: 'client',
        client_id: null,
        reason: 'Contract ended.',
      }),
    );
  });

  it('switches the kind to internal, which sends no client', async () => {
    mockJob = pending({ client: ACME, client_pending: false });
    await renderWithQuery(<ChangeClientScreen />);
    await fireEvent.press(screen.getByText('Internal job'));
    expect(screen.queryByTestId('change-client-picker')).toBeNull();
    expect(screen.getByTestId('change-client-summary')).toHaveTextContent(
      'From Acme Construction to Internal job',
    );
    await save();
    await waitFor(() =>
      expect(mockChange).toHaveBeenCalledWith(1, { kind: 'internal', client_id: null, reason: '' }),
    );
  });

  it('turns an internal job back into a client job, which needs a client', async () => {
    mockJob = pending({ kind: 'internal', client_pending: false });
    await renderWithQuery(<ChangeClientScreen />);
    await fireEvent.press(screen.getByText('Client job'));
    await save();
    expect(screen.getByTestId('change-client-problem')).toHaveTextContent(
      'Choose an active client to make this job a client job.',
    );
    expect(mockChange).not.toHaveBeenCalled();
    await fireEvent.press(screen.getByTestId('client-option-6'));
    await save();
    await waitFor(() =>
      expect(mockChange).toHaveBeenCalledWith(1, { kind: 'client', client_id: 6, reason: '' }),
    );
  });
});

describe('Crew Leaders', () => {
  beforeEach(() => {
    mockUser = makeUser('leadhand');
  });

  it('set and change the client of a job they lead, with neither kind nor "No client yet"', async () => {
    mockJob = pending({ client: ACME, client_pending: false });
    await renderWithQuery(<ChangeClientScreen />);
    expect(screen.queryByText('Internal job')).toBeNull();
    expect(screen.queryByTestId('client-option-none')).toBeNull();
    expect(screen.getByText('Only a Manager or Admin can remove a job’s client.')).toBeTruthy();
    await fireEvent.press(screen.getByTestId('client-option-6'));
    await save();
    await waitFor(() =>
      expect(mockChange).toHaveBeenCalledWith(1, { kind: 'client', client_id: 6, reason: '' }),
    );
  });

  it('can set the client of a pending job they lead', async () => {
    await renderWithQuery(<ChangeClientScreen />);
    expect(screen.queryByTestId('client-option-none')).toBeNull();
    await fireEvent.press(screen.getByTestId('client-option-5'));
    await save();
    await waitFor(() => expect(mockChange).toHaveBeenCalled());
  });

  it('are refused on a job they do not lead, and on an internal job', async () => {
    mockJob = makeJob({ id: 1, client: null, client_pending: true }, { manages_job: false });
    const view = await renderWithQuery(<ChangeClientScreen />);
    expect(screen.getByTestId('change-client-refused')).toBeTruthy();
    expect(screen.queryByTestId('change-client-save')).toBeNull();
    await view.unmount();

    mockJob = makeJob({ id: 1, kind: 'internal' }, { manages_job: true });
    await renderWithQuery(<ChangeClientScreen />);
    expect(screen.getByTestId('change-client-refused')).toBeTruthy();
  });
});

describe('Employees', () => {
  it('can not change a client at all', async () => {
    mockUser = makeUser('worker');
    await renderWithQuery(<ChangeClientScreen />);
    expect(screen.getByTestId('change-client-refused')).toBeTruthy();
    expect(mockChange).not.toHaveBeenCalled();
  });
});

describe('the reason', () => {
  it('is required, and blocks saving, when the job has attendance', async () => {
    mockJob = pending({ client_change_requires_reason: true });
    await renderWithQuery(<ChangeClientScreen />);
    expect(screen.getByText('Reason (required)')).toBeTruthy();
    expect(screen.getByTestId('reason-hint')).toHaveTextContent(
      /has attendance, so a reason is required/,
    );
    await fireEvent.press(screen.getByTestId('client-option-5'));
    await fireEvent.changeText(screen.getByTestId('change-client-reason'), '   ');
    await save();
    expect(screen.getByTestId('change-client-problem')).toHaveTextContent(
      'This job has attendance, so a reason is required.',
    );
    expect(mockChange).not.toHaveBeenCalled();

    await fireEvent.changeText(screen.getByTestId('change-client-reason'), 'Contract transferred');
    await save();
    await waitFor(() =>
      expect(mockChange).toHaveBeenCalledWith(1, {
        kind: 'client',
        client_id: 5,
        reason: 'Contract transferred',
      }),
    );
  });

  it('is optional when the app sees no attendance, and the server’s refusal still shows if a session appeared', async () => {
    mockChange.mockRejectedValue(new ApiError(400, 'client_change_reason_required', 'raw'));
    await renderWithQuery(<ChangeClientScreen />);
    expect(screen.getByText('Reason (optional)')).toBeTruthy();
    await fireEvent.press(screen.getByTestId('client-option-5'));
    await save();
    expect(await screen.findByTestId('change-client-error')).toHaveTextContent(
      'This job has attendance, so a reason is required to change its client or kind. Enter one and try again.',
    );
    expect(mockBack).not.toHaveBeenCalled();
  });
});

describe('the result', () => {
  it('says "no change" when the server saved nothing, and stays on the screen', async () => {
    mockChange.mockImplementation(async () => ({ ...mockJob })); // same updated_at: a no-op
    await renderWithQuery(<ChangeClientScreen />);
    await fireEvent.press(screen.getByTestId('client-option-5'));
    await save();
    expect(await screen.findByTestId('change-client-unchanged')).toHaveTextContent(
      'No change: the job already had this client and kind.',
    );
    expect(mockBack).not.toHaveBeenCalled();
  });

  it.each([
    ['client_clear_forbidden', 403, /Only a Manager or Admin can remove a job’s client/],
    ['field_not_editable', 403, /not allowed to change some of these fields/],
    ['job_not_editable', 403, /can change the client only of a client job they lead/],
    ['internal_job_has_client', 400, /internal job cannot have a client/],
    ['client_required', 400, /Choose an active client to make this job a client job/],
    ['client_inactive', 400, /That client is inactive/],
    ['client_change_reason_required', 400, /a reason is required to change its client or kind/],
    ['job_has_issued_invoice', 409, /on an issued invoice, so its client can’t be changed/],
  ])('shows %s in plain language', async (code, status, message) => {
    mockChange.mockRejectedValue(new ApiError(status, code, 'raw'));
    await renderWithQuery(<ChangeClientScreen />);
    await fireEvent.press(screen.getByTestId('client-option-5'));
    await save();
    expect(await screen.findByTestId('change-client-error')).toHaveTextContent(message);
    expect(mockBack).not.toHaveBeenCalled();
  });
});

describe('the caches', () => {
  it('are marked stale after a change: the job, the lists, the assignments and the clock-in options', async () => {
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const keys = {
      detail: ['jobs', 'detail', 1, { userId: 7 }],
      assigned: ['jobs', 'assigned', { userId: 7 }],
      list: ['jobs', 'list', { search: undefined }],
      mine: ['assignments', 'mine', { userId: 7 }],
      history: ['jobs', 'client-changes', 1],
    };
    for (const key of Object.values(keys)) queryClient.setQueryData(key, { old: true });
    await render(
      <QueryClientProvider client={queryClient}>
        <ChangeClientScreen />
      </QueryClientProvider>,
    );
    await fireEvent.press(screen.getByTestId('client-option-5'));
    await save();

    await waitFor(() => expect(mockBack).toHaveBeenCalled());
    for (const [name, key] of Object.entries(keys)) {
      expect({ name, stale: queryClient.getQueryState(key)?.isInvalidated }).toEqual({
        name,
        stale: true,
      });
    }
  });

  it('are left alone when nothing changed or the server refused', async () => {
    const queryClient = new QueryClient();
    queryClient.setQueryData(['assignments', 'mine', { userId: 7 }], []);
    mockChange.mockRejectedValue(new ApiError(409, 'job_has_issued_invoice', 'raw'));
    await render(
      <QueryClientProvider client={queryClient}>
        <ChangeClientScreen />
      </QueryClientProvider>,
    );
    await fireEvent.press(screen.getByTestId('client-option-5'));
    await save();
    await screen.findByTestId('change-client-error');
    expect(queryClient.getQueryState(['assignments', 'mine', { userId: 7 }])?.isInvalidated).toBe(
      false,
    );
  });
});

describe('offline', () => {
  it('disables saving with the offline message, and still reads the cached client', async () => {
    mockOnline = false;
    mockJob = pending({ client: ACME, client_pending: false });
    await renderWithQuery(<ChangeClientScreen />);
    expect(screen.getByTestId('change-client-offline')).toHaveTextContent(
      'Changing a job’s client needs an internet connection.',
    );
    expect(screen.getByTestId('change-client-save')).toBeDisabled();
    expect(screen.getByTestId('change-client-current')).toHaveTextContent('Now: Acme Construction');
    await save();
    expect(mockChange).not.toHaveBeenCalled();
  });
});

describe('client history', () => {
  const rows: JobClientChange[] = [
    {
      id: 14,
      old_kind: 'client',
      new_kind: 'internal',
      old_client: { id: 5, name: 'Beta Builders' },
      new_client: null,
      changed_by: { id: 6, name: 'Max Manager' },
      changed_at: '2026-12-02T10:15:00-05:00',
      reason: 'Office overhead',
    },
    {
      id: 9,
      old_kind: 'client',
      new_kind: 'client',
      old_client: null,
      new_client: { id: 5, name: 'Beta Builders' },
      changed_by: { id: 3, name: 'Lee Lead' },
      changed_at: '2026-11-20T09:00:00-05:00',
      reason: '',
    },
  ];

  it('lists the changes in the server’s newest-first order with kind changes and reasons', async () => {
    mockChanges = rows;
    await renderWithQuery(<ClientHistoryScreen />);

    expect(screen.getAllByTestId(/^change-\d+$/).map((n) => n.props.testID)).toEqual([
      'change-14',
      'change-9',
    ]);
    expect(screen.getByTestId('change-14')).toHaveTextContent(
      /Beta Builders → Internal job \(Client job → Internal job\)/,
    );
    expect(screen.getByTestId('change-14')).toHaveTextContent(
      /Max Manager · Reason: Office overhead/,
    );
    expect(screen.getByTestId('change-9')).toHaveTextContent(/No client yet → Beta Builders/);
    expect(screen.getByTestId('change-9')).toHaveTextContent(/Lee Lead · No reason given/);
    expect(screen.getByTestId('history-note')).toHaveTextContent(/current name/);
  });

  it('says so when the client was never changed', async () => {
    mockChanges = [];
    await renderWithQuery(<ClientHistoryScreen />);
    expect(screen.getByText('The client has not been changed.')).toBeTruthy();
  });

  it('is refused to a Crew Leader on a job they do not lead, and to Employees', async () => {
    mockUser = makeUser('leadhand');
    mockJob = makeJob({ id: 1 }, { manages_job: false });
    const view = await renderWithQuery(<ClientHistoryScreen />);
    expect(screen.getByText('You can’t see this job’s client history.')).toBeTruthy();
    await view.unmount();
    mockUser = makeUser('worker');
    await renderWithQuery(<ClientHistoryScreen />);
    expect(screen.getByText('You can’t see this job’s client history.')).toBeTruthy();
  });
});
