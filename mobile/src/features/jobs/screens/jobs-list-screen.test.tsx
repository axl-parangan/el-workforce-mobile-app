import { fireEvent, screen } from '@testing-library/react-native';

import type { CurrentUser } from '@/features/auth/schemas';
import type { Job } from '@/features/jobs/schemas';
import { makeAssignment, makeJob, makeUser } from '@/test-utils/fixtures';
import { renderWithQuery } from '@/test-utils/render';

import { JobsListScreen } from './jobs-list-screen';

let mockUser: CurrentUser;
const mockPush = jest.fn();
const mockAssigned = jest.fn();
const mockVisible = jest.fn();
const mockList = jest.fn();
const mockHistory = jest.fn();

jest.mock('@/features/auth/auth-provider', () => ({ useAuth: () => ({ user: mockUser }) }));
jest.mock('expo-router', () => ({ useRouter: () => ({ push: mockPush }) }));
jest.mock('@/features/clients/hooks', () => ({
  useClientList: () => ({
    data: { results: [{ id: 5, name: 'Acme Construction', uses_client_managers: true }] },
    isPending: false,
    isSuccess: true,
    error: null,
  }),
}));
jest.mock('../hooks', () => ({
  useAssignedJobs: () => mockAssigned(),
  useVisibleJobs: () => mockVisible(),
  useJobList: (params: unknown, enabled: boolean) => mockList(params, enabled),
  useMyAssignmentHistory: () => mockHistory(),
}));

const assignedJob = makeJob({ id: 1, name: 'Warehouse' }, { manages_job: true });
const otherJob = makeJob({ id: 2, name: 'Tower' }, { my_assignment_id: null });

function cached(data: Job[], fetchedAt = new Date().toISOString(), fromCache = false) {
  return {
    data: { data, fetchedAt, fromCache },
    isPending: false,
    isSuccess: true,
    isRefetching: false,
    error: null,
    refetch: jest.fn(),
  };
}

function page(results: Job[]) {
  return {
    data: { count: results.length, next: null, previous: null, results },
    isPending: false,
    isSuccess: true,
    error: null,
  };
}

beforeEach(() => {
  jest.clearAllMocks();
  mockList.mockReturnValue(page([assignedJob, otherJob]));
  mockAssigned.mockReturnValue(cached([assignedJob]));
  mockHistory.mockReturnValue({ data: [], isPending: false, isSuccess: true, error: null });
});

describe('Employee', () => {
  beforeEach(() => {
    mockUser = makeUser('worker');
  });

  it('shows assigned jobs and offers job creation, without company search', async () => {
    mockVisible.mockReturnValue(cached([makeJob({ id: 1, name: 'Warehouse' })]));
    await renderWithQuery(<JobsListScreen />);

    expect(screen.getByText('Assigned to you')).toBeTruthy();
    expect(screen.getByText('J-1 · Warehouse')).toBeTruthy();
    expect(screen.getByTestId('new-job')).toBeTruthy();
    expect(screen.queryByLabelText('Search')).toBeNull();
    expect(mockList).not.toHaveBeenCalled();

    await fireEvent.press(screen.getByTestId('new-job'));
    expect(mockPush).toHaveBeenCalledWith('/worker/jobs/new');
  });

  it('lists jobs they created separately, never as assigned', async () => {
    const created = makeJob(
      { id: 7, name: 'My new site', created_by: { id: mockUser.id, name: '' } },
      { my_assignment_id: null },
    );
    mockVisible.mockReturnValue(cached([created]));
    await renderWithQuery(<JobsListScreen />);

    expect(screen.getByText('You are not assigned to any jobs.')).toBeTruthy();
    expect(screen.getByText('Created by you')).toBeTruthy();
    expect(screen.getByText('J-7 · My new site')).toBeTruthy();
    expect(screen.queryByText('Assigned')).toBeNull();
  });

  it('warns when the offline copy is older than 24 hours, without blocking (M6)', async () => {
    mockVisible.mockReturnValue(cached([makeJob({ id: 1 })], '2020-01-01T00:00:00Z', true));
    await renderWithQuery(<JobsListScreen />);
    expect(screen.getByTestId('cache-stale')).toBeTruthy();
  });
});

describe('LeadHand', () => {
  beforeEach(() => {
    mockUser = makeUser('leadhand');
  });

  it('browses all jobs, marking which are assigned or led', async () => {
    await renderWithQuery(<JobsListScreen />);

    expect(mockList).toHaveBeenLastCalledWith({ search: undefined, status: 'active' }, true);
    expect(screen.getByText('J-1 · Warehouse')).toBeTruthy();
    expect(screen.getByText('You lead')).toBeTruthy();
    expect(screen.getByText('J-2 · Tower')).toBeTruthy();
    expect(screen.getByText('Not assigned')).toBeTruthy();
    expect(screen.getByTestId('new-job')).toBeTruthy();
  });

  it('filters to the jobs they lead from the offline cache', async () => {
    mockAssigned.mockReturnValue(
      cached([assignedJob, makeJob({ id: 3, name: 'Joined' }, { manages_job: false })]),
    );
    await renderWithQuery(<JobsListScreen />);

    await fireEvent.press(screen.getByText('Assigned'));
    expect(screen.getByText('J-3 · Joined')).toBeTruthy();

    await fireEvent.press(screen.getByText('I lead'));
    expect(screen.getByText('J-1 · Warehouse')).toBeTruthy();
    expect(screen.queryByText('J-3 · Joined')).toBeNull();
  });

  it('shows their assignment history, including jobs they joined themselves', async () => {
    mockHistory.mockReturnValue({
      data: [
        makeAssignment(5, { status: 'ended', assigned_by: { id: mockUser.id, name: '' } }),
        makeAssignment(1, { is_lead_hand: true }),
      ],
      isPending: false,
      isSuccess: true,
      error: null,
    });
    await renderWithQuery(<JobsListScreen />);
    await fireEvent.press(screen.getByText('History'));

    expect(screen.getByTestId('my-assignment-105')).toHaveTextContent(/Ended.*joined yourself/);
    expect(screen.getByTestId('my-assignment-101')).toHaveTextContent(/Active · Crew Leader/);
  });
});

it('gives Managers the company-wide search', async () => {
  mockUser = makeUser('manager');
  await renderWithQuery(<JobsListScreen />);

  expect(screen.getByLabelText('Search')).toBeTruthy();
  expect(screen.queryByText('History')).toBeNull();
  await fireEvent.changeText(screen.getByLabelText('Search'), 'tow');
  expect(mockList).toHaveBeenLastCalledWith({ search: 'tow', status: 'active' }, true);
  expect(mockAssigned).not.toHaveBeenCalled();
});

describe('Jobs to classify and filters (Managers and Admins)', () => {
  const pendingPage = (n: number) => ({
    data: {
      count: n,
      next: null,
      previous: null,
      results: Array.from({ length: n }, (_, i) =>
        makeJob({ id: i + 1, client: null, client_pending: true }),
      ),
    },
    isPending: false,
    isSuccess: true,
    error: null,
  });
  const forParams = (classify: ReturnType<typeof pendingPage>) => (params: { kind?: string }) =>
    params.kind === 'client' && 'client_pending' in params ? classify : page([assignedJob]);

  it.each(['manager', 'admin'] as const)('%s sees the count and opens the screen', async (role) => {
    mockUser = makeUser(role);
    mockList.mockImplementation(forParams(pendingPage(3)));
    await renderWithQuery(<JobsListScreen />);
    expect(mockList).toHaveBeenCalledWith({ kind: 'client', client_pending: true }, true);
    expect(screen.getByTestId('jobs-to-classify')).toHaveTextContent('Jobs to classify (3)');
    await fireEvent.press(screen.getByTestId('jobs-to-classify'));
    expect(mockPush).toHaveBeenCalledWith(`/${role}/jobs/classify`);
  });

  it('hides the entry at zero, and from Crew Leaders', async () => {
    mockUser = makeUser('manager');
    mockList.mockImplementation(forParams(pendingPage(0)));
    const view = await renderWithQuery(<JobsListScreen />);
    expect(screen.queryByTestId('jobs-to-classify')).toBeNull();
    await view.unmount();
    mockUser = makeUser('leadhand');
    mockList.mockImplementation(forParams(pendingPage(3)));
    await renderWithQuery(<JobsListScreen />);
    expect(screen.queryByTestId('jobs-to-classify')).toBeNull();
    expect(screen.queryByTestId('toggle-filters')).toBeNull();
  });

  it('sends the client, kind and "No client yet" filters', async () => {
    mockUser = makeUser('manager');
    mockList.mockImplementation(forParams(pendingPage(0)));
    await renderWithQuery(<JobsListScreen />);
    await fireEvent.press(screen.getByTestId('toggle-filters'));

    await fireEvent.press(screen.getByTestId('client-option-5'));
    expect(mockList).toHaveBeenLastCalledWith(
      { search: undefined, status: 'active', client_id: 5 },
      true,
    );
    await fireEvent.press(screen.getByText('Internal'));
    expect(mockList).toHaveBeenLastCalledWith(
      { search: undefined, status: 'active', client_id: 5, kind: 'internal' },
      true,
    );
    await fireEvent.press(screen.getByTestId('client-option-none'));
    await fireEvent.press(screen.getByText('No client yet'));
    expect(mockList).toHaveBeenLastCalledWith(
      { search: undefined, status: 'active', kind: 'internal', client_pending: true },
      true,
    );
  });
});
