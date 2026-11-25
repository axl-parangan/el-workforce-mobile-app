import { fireEvent, screen } from '@testing-library/react-native';

import { NetworkError } from '@/api/errors';

import type { CurrentUser } from '@/features/auth/schemas';
import type { Job } from '@/features/jobs/schemas';
import { makeJob, makeUser } from '@/test-utils/fixtures';
import { renderWithQuery as render } from '@/test-utils/render';

import { JobDetailScreen } from './job-detail-screen';

let mockUser: CurrentUser;
let mockJob: Job;
let mockOnline: boolean | undefined = true;
const mockSelfAssign = jest.fn();

jest.mock('@/features/auth/auth-provider', () => ({ useAuth: () => ({ user: mockUser }) }));
jest.mock('expo-router', () => ({
  Stack: { Screen: () => null },
  useLocalSearchParams: () => ({ id: '1' }),
  useRouter: () => ({ push: jest.fn() }),
}));
jest.mock('@/hooks/use-network-status', () => ({
  useNetworkStatus: () => ({ isOnline: mockOnline }),
}));
jest.mock('../api', () => ({ selfAssign: (id: number) => mockSelfAssign(id) }));
jest.mock('../hooks', () => ({
  jobKeys: { all: ['jobs'] },
  useJob: () => ({
    data: { data: mockJob, fetchedAt: new Date().toISOString(), fromCache: false },
    isPending: false,
    isError: false,
    refetch: jest.fn(),
  }),
  useAssignedJobs: () => ({ data: undefined }),
}));

const ACTIONS = ['open-crew', 'open-assignments', 'open-attendance', 'open-lead-hand', 'edit-job'];

function visibleActions() {
  return ACTIONS.filter((id) => screen.queryByTestId(id));
}

it('shows Employees the job but no crew or management actions', async () => {
  mockUser = makeUser('worker');
  mockJob = makeJob({ name: 'Warehouse' });
  await render(<JobDetailScreen />);
  expect(screen.getByText('Warehouse')).toBeTruthy();
  expect(screen.getByText('You are assigned to this job.')).toBeTruthy();
  expect(visibleActions()).toEqual([]);
});

it('shows LeadHands crew actions only on jobs they manage', async () => {
  mockUser = makeUser('leadhand');
  mockJob = makeJob({}, { manages_job: true, is_lead_hand: true });
  await render(<JobDetailScreen />);
  expect(visibleActions()).toEqual([
    'open-crew',
    'open-assignments',
    'open-attendance',
    'edit-job',
  ]);
  expect(screen.getByText('Crew Leader assignments')).toBeTruthy();
});

it('shows a LeadHand nothing extra on a job they work on but do not manage', async () => {
  mockUser = makeUser('leadhand');
  mockJob = makeJob({}, { manages_job: false });
  await render(<JobDetailScreen />);
  expect(visibleActions()).toEqual([]);
});

it.each(['manager', 'admin'] as const)('shows %s every management action', async (role) => {
  mockUser = makeUser(role);
  mockJob = makeJob({}, { manages_job: false, my_assignment_id: null });
  await render(<JobDetailScreen />);
  expect(visibleActions()).toEqual(ACTIONS);
  expect(screen.getByText('Manage assignments')).toBeTruthy();
});

describe('LeadHand self-assignment', () => {
  beforeEach(() => {
    mockUser = makeUser('leadhand');
    mockJob = makeJob({ id: 9, job_number: 'J-9' }, { manages_job: false, my_assignment_id: null });
    mockOnline = true;
    mockSelfAssign.mockReset();
  });

  it('is offered on a job they are not assigned to, and confirms only after the server accepts', async () => {
    mockSelfAssign.mockResolvedValue({
      job: { id: 9, job_number: 'J-9' },
      results: [
        {
          employee_id: 30,
          status: 'assigned',
          code: 'assigned',
          message: 'Assigned.',
          assignment: null,
        },
      ],
    });
    await render(<JobDetailScreen />);
    expect(visibleActions()).toEqual([]); // no management actions
    expect(screen.queryByTestId('self-assign-result')).toBeNull();

    await fireEvent.press(screen.getByTestId('self-assign'));

    expect(mockSelfAssign).toHaveBeenCalledWith(9);
    expect(await screen.findByTestId('self-assign-result')).toHaveTextContent(
      'You joined J-9 as a crew member. You can now clock in here.',
    );
  });

  it('shows the server’s rejection', async () => {
    mockSelfAssign.mockResolvedValue({
      job: { id: 9, job_number: 'J-9' },
      results: [
        {
          employee_id: 30,
          status: 'rejected',
          code: 'already_assigned',
          message: 'Already actively assigned to job J-9.',
          assignment: null,
        },
      ],
    });
    await render(<JobDetailScreen />);
    await fireEvent.press(screen.getByTestId('self-assign'));
    expect(await screen.findByTestId('self-assign-result')).toHaveTextContent(
      'Already actively assigned to job J-9.',
    );
  });

  it('explains that joining needs a connection, and never pretends it worked', async () => {
    mockSelfAssign.mockRejectedValue(new NetworkError());
    await render(<JobDetailScreen />);
    await fireEvent.press(screen.getByTestId('self-assign'));
    expect(await screen.findByTestId('self-assign-result')).toHaveTextContent(/offline/);

    mockOnline = false;
    await render(<JobDetailScreen />);
    expect(screen.getByText('Joining a job needs an internet connection.')).toBeTruthy();
  });

  it('is not offered on jobs they are already assigned to, or that do not accept assignments', async () => {
    mockJob = makeJob({ id: 9 }, { manages_job: false, my_assignment_id: 3 });
    await render(<JobDetailScreen />);
    expect(screen.queryByTestId('self-assign')).toBeNull();

    mockJob = makeJob({ id: 9, status: 'completed' }, { my_assignment_id: null });
    await render(<JobDetailScreen />);
    expect(screen.queryByTestId('self-assign')).toBeNull();
  });
});

it('tells an Employee about a job they created but are not assigned to', async () => {
  mockUser = makeUser('worker');
  mockJob = makeJob(
    { created_by: { id: mockUser.id, name: '' } },
    { manages_job: false, my_assignment_id: null },
  );
  await render(<JobDetailScreen />);
  expect(screen.getByText(/You created this job but are not assigned to it/)).toBeTruthy();
  expect(screen.queryByTestId('self-assign')).toBeNull();
  expect(visibleActions()).toEqual([]);
});
