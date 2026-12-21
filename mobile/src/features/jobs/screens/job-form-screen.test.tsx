/**
 * The job form (ADR 012, Phase 2e): a create sends the kind (Managers and Admins), the client (anyone
 * with jobs.set_client) and the site; an edit changes the site only. The API is mocked.
 */
import { fireEvent, screen, waitFor } from '@testing-library/react-native';

import type { CurrentUser } from '@/features/auth/schemas';
import { makeJob, makeUser } from '@/test-utils/fixtures';
import { renderWithQuery as render } from '@/test-utils/render';

import type { Job } from '../schemas';
import { EditJobScreen, NewJobScreen } from './job-form-screen';

let mockUser: CurrentUser;
let mockJob: Job;
const mockCreate = jest.fn();
const mockUpdate = jest.fn();
const mockReplace = jest.fn();
const mockBack = jest.fn();
let mockClientParams: object[] = [];

jest.mock('@/features/auth/auth-provider', () => ({ useAuth: () => ({ user: mockUser }) }));
jest.mock('expo-router', () => ({
  Stack: { Screen: () => null },
  useLocalSearchParams: () => ({ id: '1' }),
  useRouter: () => ({ replace: mockReplace, back: mockBack, push: jest.fn() }),
}));
jest.mock('../api', () => ({
  createJob: (input: unknown) => mockCreate(input),
  updateJob: (id: number, input: unknown) => mockUpdate(id, input),
}));
jest.mock('../hooks', () => ({
  jobKeys: { all: ['jobs'], myAssignments: ['assignments', 'mine'] },
  useJob: () => ({
    data: { data: mockJob, fetchedAt: new Date().toISOString(), fromCache: false },
    isPending: false,
    error: null,
  }),
}));
jest.mock('@/features/clients/hooks', () => ({
  useClientList: (params: object) => {
    mockClientParams.push(params);
    return {
      data: {
        results: [
          { id: 5, name: 'Acme Construction', uses_client_managers: true },
          { id: 6, name: 'Beta Builders', uses_client_managers: false },
        ],
      },
      isPending: false,
      isSuccess: true,
      error: null,
    };
  },
}));
jest.mock('@/lib/location', () => ({ capturePunchLocation: jest.fn() }));

beforeEach(() => {
  jest.clearAllMocks();
  mockClientParams = [];
  mockCreate.mockResolvedValue({ id: 77 });
  mockUpdate.mockResolvedValue({ id: 1 });
});

async function fillBasics() {
  await fireEvent.changeText(screen.getByLabelText('Job number'), 'J-200');
  await fireEvent.changeText(screen.getByLabelText('Name'), 'Warehouse');
}

describe('creating a job as a Manager or Admin', () => {
  it.each(['manager', 'admin'] as const)(
    '%s sends the kind, the chosen client and the site',
    async (role) => {
      mockUser = makeUser(role);
      await render(<NewJobScreen />);
      await fillBasics();
      await fireEvent.changeText(screen.getByTestId('job-site'), '  Tower B, level 3 ');
      await fireEvent.press(screen.getByTestId('client-option-5'));
      expect(screen.getByTestId('client-selected')).toHaveTextContent(
        'Selected: Acme Construction',
      );
      await fireEvent.press(screen.getByTestId('save-job'));

      await waitFor(() => expect(mockCreate).toHaveBeenCalledTimes(1));
      expect(mockCreate.mock.calls[0]![0]).toMatchObject({
        job_number: 'J-200',
        name: 'Warehouse',
        site: 'Tower B, level 3',
        kind: 'client',
        client_id: 5,
      });
      await waitFor(() => expect(mockReplace).toHaveBeenCalledWith(`/${role}/jobs/77`));
    },
  );

  it('"No client yet" is the default and sends an explicit null', async () => {
    mockUser = makeUser('admin');
    await render(<NewJobScreen />);
    expect(screen.getByTestId('client-selected')).toHaveTextContent('No client yet selected.');
    await fillBasics();
    await fireEvent.press(screen.getByTestId('save-job'));

    await waitFor(() => expect(mockCreate).toHaveBeenCalled());
    const body = mockCreate.mock.calls[0]![0] as Record<string, unknown>;
    expect(body.kind).toBe('client');
    expect(body).toHaveProperty('client_id', null);
    expect(body).not.toHaveProperty('site'); // nothing typed
  });

  it('lets the client be chosen and then cleared again', async () => {
    mockUser = makeUser('manager');
    await render(<NewJobScreen />);
    await fireEvent.press(screen.getByTestId('client-option-6'));
    await fireEvent.press(screen.getByTestId('client-option-none'));
    await fillBasics();
    await fireEvent.press(screen.getByTestId('save-job'));
    await waitFor(() => expect(mockCreate).toHaveBeenCalled());
    expect(mockCreate.mock.calls[0]![0]).toHaveProperty('client_id', null);
  });

  it('an internal job sends no client and hides the picker', async () => {
    mockUser = makeUser('admin');
    await render(<NewJobScreen />);
    await fireEvent.press(screen.getByText('Internal job'));
    expect(screen.queryByTestId('job-client-card')).toBeNull();
    await fillBasics();
    await fireEvent.press(screen.getByTestId('save-job'));

    await waitFor(() => expect(mockCreate).toHaveBeenCalled());
    const body = mockCreate.mock.calls[0]![0] as Record<string, unknown>;
    expect(body.kind).toBe('internal');
    expect(body).not.toHaveProperty('client_id');
  });

  it('searches only active clients', async () => {
    mockUser = makeUser('manager');
    await render(<NewJobScreen />);
    await fireEvent.changeText(screen.getByTestId('client-search'), ' acme ');
    expect(mockClientParams.at(-1)).toEqual({ search: 'acme', is_active: true });
  });
});

describe('creating a job without every right', () => {
  it('hides the kind from a Crew Leader, who still picks a client and sends no kind', async () => {
    mockUser = makeUser('leadhand');
    await render(<NewJobScreen />);
    expect(screen.queryByText('Internal job')).toBeNull();
    expect(screen.getByTestId('job-client-card')).toBeTruthy();
    await fillBasics();
    await fireEvent.press(screen.getByTestId('client-option-6'));
    await fireEvent.press(screen.getByTestId('save-job'));

    await waitFor(() => expect(mockCreate).toHaveBeenCalled());
    const body = mockCreate.mock.calls[0]![0] as Record<string, unknown>;
    expect(body.client_id).toBe(6);
    expect(body).not.toHaveProperty('kind');
  });

  it('shows an Employee the site but neither kind nor client, and sends neither', async () => {
    mockUser = makeUser('worker');
    await render(<NewJobScreen />);
    expect(screen.getByTestId('job-site')).toBeTruthy();
    expect(screen.queryByTestId('job-client-card')).toBeNull();
    expect(screen.queryByText('Internal job')).toBeNull();
    await fillBasics();
    await fireEvent.changeText(screen.getByTestId('job-site'), 'Yard');
    await fireEvent.press(screen.getByTestId('save-job'));

    await waitFor(() => expect(mockCreate).toHaveBeenCalled());
    const body = mockCreate.mock.calls[0]![0] as Record<string, unknown>;
    expect(body.site).toBe('Yard');
    expect(body).not.toHaveProperty('kind');
    expect(body).not.toHaveProperty('client_id');
  });

  it('refuses a site longer than 200 characters before sending', async () => {
    mockUser = makeUser('manager');
    await render(<NewJobScreen />);
    await fillBasics();
    await fireEvent.changeText(screen.getByTestId('job-site'), 'x'.repeat(201));
    await fireEvent.press(screen.getByTestId('save-job'));
    expect(await screen.findByText('The site can be at most 200 characters.')).toBeTruthy();
    expect(mockCreate).not.toHaveBeenCalled();
  });
});

describe('editing a job', () => {
  beforeEach(() => {
    mockJob = makeJob({
      id: 1,
      site: 'Tower A',
      client: { id: 5, name: 'Acme', uses_client_managers: true },
    });
  });

  it('edits the site, and shows no kind or client controls (they change through Change client)', async () => {
    mockUser = makeUser('manager');
    await render(<EditJobScreen />);
    expect(screen.queryByTestId('job-client-card')).toBeNull();
    expect(screen.queryByText('Internal job')).toBeNull();
    expect(screen.getByTestId('job-site').props.value).toBe('Tower A');

    await fireEvent.changeText(screen.getByTestId('job-site'), 'Tower B');
    await fireEvent.press(screen.getByTestId('save-job'));

    await waitFor(() => expect(mockUpdate).toHaveBeenCalledTimes(1));
    expect(mockUpdate).toHaveBeenCalledWith(1, { site: 'Tower B' });
  });

  it('says nothing changed when only untouched', async () => {
    mockUser = makeUser('manager');
    await render(<EditJobScreen />);
    await fireEvent.press(screen.getByTestId('save-job'));
    expect(await screen.findByText('Nothing has changed.')).toBeTruthy();
    expect(mockUpdate).not.toHaveBeenCalled();
  });

  it('lets a Crew Leader who leads the job edit its site', async () => {
    mockUser = makeUser('leadhand');
    mockJob = { ...mockJob, viewer: { ...mockJob.viewer, manages_job: true } };
    await render(<EditJobScreen />);
    await fireEvent.changeText(screen.getByTestId('job-site'), 'Yard');
    await fireEvent.press(screen.getByTestId('save-job'));
    await waitFor(() => expect(mockUpdate).toHaveBeenCalledWith(1, { site: 'Yard' }));
  });
});
