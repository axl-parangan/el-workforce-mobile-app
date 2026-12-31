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
const mockPush = jest.fn();

jest.mock('@/features/auth/auth-provider', () => ({ useAuth: () => ({ user: mockUser }) }));
jest.mock('expo-router', () => ({
  Stack: { Screen: () => null },
  useLocalSearchParams: () => ({ id: '1' }),
  useRouter: () => ({ push: mockPush }),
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

describe('the Client section (ADR 012, Phase 2e)', () => {
  const ACME = { id: 5, name: 'Acme Construction', uses_client_managers: true };

  beforeEach(() => {
    mockOnline = true;
  });

  it('shows the kind, the client, its Client Managers and the site', async () => {
    mockUser = makeUser('manager');
    mockJob = makeJob({
      client: ACME,
      client_managers: [
        { id: 9, name: 'Jane Smith' },
        { id: 10, name: 'Will Moodie' },
      ],
      site: 'Tower B, level 3',
    });
    await render(<JobDetailScreen />);
    expect(screen.getByTestId('job-kind')).toHaveTextContent('Kind: Client job');
    expect(screen.getByTestId('job-client')).toHaveTextContent('Client: Acme Construction');
    expect(screen.getByTestId('job-client-managers')).toHaveTextContent(
      'Client Managers: Jane Smith, Will Moodie',
    );
    expect(screen.getByTestId('job-site')).toHaveTextContent('Site: Tower B, level 3');
    expect(screen.queryByTestId('client-pending-badge')).toBeNull();
  });

  it('says so when the client uses no Client Managers, or none are active', async () => {
    mockUser = makeUser('manager');
    mockJob = makeJob({ client: { ...ACME, uses_client_managers: false } });
    const view = await render(<JobDetailScreen />);
    expect(screen.getByTestId('job-client-managers')).toHaveTextContent(
      'This client does not use Client Managers.',
    );
    await view.unmount();
    mockJob = makeJob({ client: ACME, client_managers: [] });
    await render(<JobDetailScreen />);
    expect(screen.getByTestId('job-client-managers')).toHaveTextContent(
      'Client Managers: none active',
    );
  });

  it('warns "No client yet" for a client-pending job', async () => {
    mockUser = makeUser('manager');
    mockJob = makeJob({ client: null, client_pending: true });
    await render(<JobDetailScreen />);
    expect(screen.getByTestId('job-client')).toHaveTextContent('Client: No client yet');
    expect(screen.getByTestId('client-pending-badge')).toHaveTextContent('Needs a client');
    expect(screen.getByTestId('job-site')).toHaveTextContent('Site: Not set');
  });

  it('shows an internal job as such, with no client to find', async () => {
    mockUser = makeUser('manager');
    mockJob = makeJob({ kind: 'internal', client: null });
    await render(<JobDetailScreen />);
    expect(screen.getByTestId('job-kind')).toHaveTextContent('Kind: Internal job');
    expect(screen.getByTestId('job-client')).toHaveTextContent(/never invoiced/);
    expect(screen.queryByTestId('client-pending-badge')).toBeNull();
  });

  it('offers Change client and Client history to Managers, Admins and a Crew Leader on their job', async () => {
    for (const [user, job] of [
      [makeUser('manager'), makeJob({}, { manages_job: false })],
      [makeUser('admin'), makeJob({}, { manages_job: false })],
      [makeUser('leadhand'), makeJob({}, { manages_job: true })],
    ] as const) {
      mockUser = user;
      mockJob = job;
      const view = await render(<JobDetailScreen />);
      expect(screen.getByTestId('change-client')).toBeEnabled();
      expect(screen.getByTestId('client-history-button')).toBeTruthy();
      await view.unmount();
    }
  });

  it('offers neither to an Employee or to a Crew Leader on a job they do not lead', async () => {
    for (const [user, job] of [
      [makeUser('worker'), makeJob()],
      [makeUser('leadhand'), makeJob({}, { manages_job: false })],
      [makeUser('leadhand'), makeJob({ kind: 'internal' }, { manages_job: true })],
    ] as const) {
      mockUser = user;
      mockJob = job;
      const view = await render(<JobDetailScreen />);
      expect(screen.queryByTestId('change-client')).toBeNull();
      await view.unmount();
    }
    // Still readable: Employees see the client section itself.
    mockUser = makeUser('worker');
    mockJob = makeJob({ client: ACME });
    await render(<JobDetailScreen />);
    expect(screen.getByTestId('job-client')).toHaveTextContent(/Acme Construction/);
  });

  it('disables Change client offline, with the message, while the cached client stays readable', async () => {
    mockOnline = false;
    mockUser = makeUser('manager');
    mockJob = makeJob({ client: ACME });
    await render(<JobDetailScreen />);
    expect(screen.getByTestId('change-client')).toBeDisabled();
    expect(screen.getByTestId('change-client-offline-note')).toHaveTextContent(
      'Changing the client needs an internet connection.',
    );
    expect(screen.getByTestId('job-client')).toHaveTextContent('Client: Acme Construction');
  });

  it('opens the change and history screens in the role’s own group', async () => {
    mockUser = makeUser('manager');
    mockJob = makeJob({ id: 1 });
    await render(<JobDetailScreen />);
    await fireEvent.press(screen.getByTestId('change-client'));
    await fireEvent.press(screen.getByTestId('client-history-button'));
    expect(mockPush).toHaveBeenNthCalledWith(1, '/manager/jobs/1/client');
    expect(mockPush).toHaveBeenNthCalledWith(2, '/manager/jobs/1/client-history');
  });
});

describe('the Notes section (ADR 017)', () => {
  it('shows "Notes (N)" and opens the notes screen when the server says the viewer may', async () => {
    mockUser = makeUser('worker');
    mockJob = makeJob({ id: 1, can_view_notes: true, notes_count: 3 });
    await render(<JobDetailScreen />);
    expect(screen.getByTestId('notes-section')).toHaveTextContent(/Notes \(3\)/);
    await fireEvent.press(screen.getByTestId('open-notes'));
    expect(mockPush).toHaveBeenCalledWith('/worker/jobs/1/notes');
  });

  it.each(['worker', 'leadhand', 'manager', 'admin'] as const)(
    'hides it for a %s when the flag is false, whatever the role',
    async (role) => {
      mockUser = makeUser(role);
      mockJob = makeJob({ id: 1, can_view_notes: false, notes_count: 0 });
      await render(<JobDetailScreen />);
      expect(screen.queryByTestId('notes-section')).toBeNull();
    },
  );

  it('shows it to a Manager who is not assigned, because the server said so', async () => {
    mockUser = makeUser('manager');
    mockJob = makeJob({ id: 1, can_view_notes: true, notes_count: 0 }, { my_assignment_id: null });
    await render(<JobDetailScreen />);
    expect(screen.getByTestId('notes-section')).toHaveTextContent(/Notes \(0\)/);
  });
});
