/** "Jobs to classify" (ADR 012, Phase 2e): single and bulk actions. The API is mocked. */
import { fireEvent, screen, waitFor } from '@testing-library/react-native';

import { ApiError } from '@/api/errors';
import { makeJob } from '@/test-utils/fixtures';
import { renderWithQuery } from '@/test-utils/render';

import { CLIENT_MANAGER_HINT, ClassifyJobsScreen } from './classify-jobs-screen';

let mockOnline: boolean | undefined = true;
const mockPush = jest.fn();
const mockChange = jest.fn();
let mockJobs: ReturnType<typeof makeJob>[] = [];

jest.mock('@/features/auth/auth-provider', () => ({
  useAuth: () => ({ user: { role: 'manager' } }),
}));
jest.mock('@/features/auth/capabilities', () => ({
  useRolePath: () => (path: string) => `/manager${path}`,
}));
jest.mock('@/hooks/use-network-status', () => ({
  useNetworkStatus: () => ({ isOnline: mockOnline }),
}));
jest.mock('expo-router', () => ({ useRouter: () => ({ push: mockPush }) }));
jest.mock('../api', () => ({
  changeJobClient: (id: number, input: unknown) => mockChange(id, input),
}));
jest.mock('../hooks', () => ({
  jobKeys: { all: ['jobs'], clientChanges: (id: number) => ['jobs', 'client-changes', id] },
  useJobList: () => ({
    data: { count: mockJobs.length, results: mockJobs },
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

const job = (id: number, number: string, extra = {}) =>
  makeJob(
    {
      id,
      job_number: number,
      name: `Job ${number}`,
      client: null,
      client_pending: true,
      site: 'Tower B',
      client_change_requires_reason: false,
      updated_at: '2026-11-01T08:00:00-04:00',
      ...extra,
    },
    { manages_job: false },
  );

beforeEach(() => {
  jest.clearAllMocks();
  mockOnline = true;
  mockJobs = [
    job(2, 'J-20'),
    job(1, 'J-9', { lead_hand: { employee_id: 7, name: 'Lee Lead' } }),
    job(3, 'J-100', { client_change_requires_reason: true }),
  ];
  mockChange.mockImplementation(async (id: number) => ({
    ...mockJobs.find((j) => j.id === id),
    updated_at: '2026-12-20T10:00:00-05:00',
  }));
});

it('lists the jobs by job number with site and lead hand', async () => {
  await renderWithQuery(<ClassifyJobsScreen />);
  const order = screen.getAllByTestId(/^classify-\d+$/).map((n) => n.props.testID);
  expect(order).toEqual(['classify-1', 'classify-2', 'classify-3']);
  expect(screen.getByTestId('classify-1')).toHaveTextContent(/J-9 · Job J-9/);
  expect(screen.getByTestId('classify-1')).toHaveTextContent(/Tower B/);
  expect(screen.getByTestId('classify-1')).toHaveTextContent(/Lead hand: Lee Lead/);
});

it('"Set client" and "Mark internal" open the Change client screen', async () => {
  await renderWithQuery(<ClassifyJobsScreen />);
  await fireEvent.press(screen.getByTestId('set-client-2'));
  await fireEvent.press(screen.getByTestId('mark-internal-2'));
  expect(mockPush).toHaveBeenNthCalledWith(1, '/manager/jobs/2/client');
  expect(mockPush).toHaveBeenNthCalledWith(2, '/manager/jobs/2/client?kind=internal');
});

describe('bulk', () => {
  it('applies one client to each selected job in turn, with a result per job', async () => {
    mockChange.mockImplementation(async (id: number) => {
      if (id === 1) return { ...mockJobs[1] }; // same updated_at: no change
      if (id === 2) throw new ApiError(409, 'job_has_issued_invoice', 'raw');
      return { ...mockJobs[2], updated_at: '2026-12-20T10:00:00-05:00' };
    });
    await renderWithQuery(<ClassifyJobsScreen />);
    for (const id of [1, 2, 3]) await fireEvent.press(screen.getByTestId(`select-${id}`));
    await fireEvent.press(screen.getByTestId('client-option-5'));
    await fireEvent.changeText(screen.getByTestId('classify-reason'), 'Contract signed');
    await fireEvent.press(screen.getByTestId('classify-apply'));

    await waitFor(() => expect(mockChange).toHaveBeenCalledTimes(3));
    expect(mockChange.mock.calls.map((c) => c[0])).toEqual([1, 2, 3]);
    expect(mockChange).toHaveBeenCalledWith(1, {
      kind: 'client',
      client_id: 5,
      reason: 'Contract signed',
    });
    expect(await screen.findByTestId('result-3')).toHaveTextContent('Done');
    expect(screen.getByTestId('result-1')).toHaveTextContent('No change');
    expect(screen.getByTestId('result-2')).toHaveTextContent(/Refused: .*issued invoice/);
  });

  it('shows the Client Manager hint for a client that uses them, on a job with attendance', async () => {
    await renderWithQuery(<ClassifyJobsScreen />);
    await fireEvent.press(screen.getByTestId('select-3'));
    await fireEvent.press(screen.getByTestId('select-1'));
    await fireEvent.press(screen.getByTestId('client-option-5'));
    await fireEvent.changeText(screen.getByTestId('classify-reason'), 'Signed');
    await fireEvent.press(screen.getByTestId('classify-apply'));
    expect(await screen.findByTestId('hint-3')).toHaveTextContent(CLIENT_MANAGER_HINT);
    expect(screen.queryByTestId('hint-1')).toBeNull(); // no attendance
  });

  it('shows no hint for a client without Client Managers', async () => {
    await renderWithQuery(<ClassifyJobsScreen />);
    await fireEvent.press(screen.getByTestId('select-3'));
    await fireEvent.press(screen.getByTestId('client-option-6'));
    await fireEvent.changeText(screen.getByTestId('classify-reason'), 'Signed');
    await fireEvent.press(screen.getByTestId('classify-apply'));
    expect(await screen.findByTestId('result-3')).toHaveTextContent('Done');
    expect(screen.queryByTestId('hint-3')).toBeNull();
  });

  it('can mark the selection internal', async () => {
    await renderWithQuery(<ClassifyJobsScreen />);
    await fireEvent.press(screen.getByTestId('select-1'));
    await fireEvent.press(screen.getByText('Internal'));
    await fireEvent.press(screen.getByTestId('classify-apply'));
    await waitFor(() =>
      expect(mockChange).toHaveBeenCalledWith(1, { kind: 'internal', client_id: null, reason: '' }),
    );
  });

  it('asks first for a reason when a selected job has attendance, and for a selection and client', async () => {
    await renderWithQuery(<ClassifyJobsScreen />);
    await fireEvent.press(screen.getByTestId('classify-apply'));
    expect(screen.getByTestId('classify-problem')).toHaveTextContent('Select at least one job.');
    await fireEvent.press(screen.getByTestId('select-3'));
    await fireEvent.press(screen.getByTestId('classify-apply'));
    expect(screen.getByTestId('classify-problem')).toHaveTextContent(/Choose a client/);
    await fireEvent.press(screen.getByTestId('client-option-5'));
    await fireEvent.press(screen.getByTestId('classify-apply'));
    expect(screen.getByTestId('classify-problem')).toHaveTextContent(/reason is required/);
    expect(mockChange).not.toHaveBeenCalled();
  });
});

it('disables every change action offline', async () => {
  mockOnline = false;
  await renderWithQuery(<ClassifyJobsScreen />);
  expect(screen.getByTestId('classify-offline')).toHaveTextContent(/needs an internet connection/);
  expect(screen.getByTestId('classify-apply')).toBeDisabled();
  expect(screen.getByTestId('set-client-1')).toBeDisabled();
  expect(screen.getByTestId('mark-internal-1')).toBeDisabled();
  expect(screen.getByTestId('classify-1')).toHaveTextContent(/J-9/);
});
