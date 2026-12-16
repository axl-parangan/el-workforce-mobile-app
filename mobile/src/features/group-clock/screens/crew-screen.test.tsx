import { fireEvent, render, screen, waitFor } from '@testing-library/react-native';

import { NetworkError } from '@/api/errors';
import type { CurrentUser } from '@/features/auth/schemas';
import type { PunchPayload } from '@/features/timekeeping/punch-events';
import type { Crew } from '@/features/timekeeping/schemas';
import { makeJob, makeUser } from '@/test-utils/fixtures';

import { CrewScreen } from './crew-screen';

let mockUser: CurrentUser;
let mockManages = true;
const mockPunch = jest.fn();
const mockSubmit = jest.fn();

const mockCrew: Crew = {
  job: { id: 1, job_number: 'J-1' },
  crew: [
    {
      employee: { id: 30, name: 'Ana', has_account: true },
      assignment_id: 1,
      clocked_in: false,
      open_session: null,
    },
    {
      employee: { id: 40, name: 'Field Hand', has_account: false },
      assignment_id: 2,
      clocked_in: true,
      open_session: { id: 9, job: { id: 1, job_number: 'J-1', name: 'Job 1' }, clock_in_at: null },
    },
  ],
};

jest.mock('@/features/auth/auth-provider', () => ({ useAuth: () => ({ user: mockUser }) }));
jest.mock('expo-router', () => ({
  Stack: { Screen: () => null },
  useLocalSearchParams: () => ({ id: '1' }),
}));
jest.mock('@tanstack/react-query', () => ({
  useQueryClient: () => ({ invalidateQueries: jest.fn() }),
}));
jest.mock('@/lib/location', () => ({
  capturePunchLocation: async () => ({ status: 'unavailable', reason: 'timeout' }),
}));
jest.mock('@/lib/ids', () => {
  let n = 0;
  return { newClientId: () => `event-${++n}` };
});
jest.mock('@/features/jobs/hooks', () => ({
  useJob: () => ({
    data: { data: mockJobFor(), fetchedAt: new Date().toISOString(), fromCache: false },
    isPending: false,
  }),
}));
jest.mock('@/features/timekeeping/hooks', () => ({
  ...jest.requireActual('@/features/timekeeping/hooks'),
  useCrew: () => ({
    data: { data: mockCrew, fetchedAt: new Date().toISOString(), fromCache: false },
    isPending: false,
    isSuccess: true,
    refetch: jest.fn(),
  }),
  usePunch: () => mockPunch,
}));
jest.mock('@/features/timekeeping/api', () => ({
  submitPunch: (payload: unknown) => mockSubmit(payload),
}));
jest.mock('@/features/timekeeping/components/sync-status', () => ({ SyncStatus: () => null }));

let mockClient: object | null = null;
let mockManagers: { id: number; name: string }[] = [];

function mockJobFor() {
  return {
    ...makeJob({ id: 1 }, { manages_job: mockManages }),
    client: mockClient as never,
    client_managers: mockManagers,
  };
}

function batchFor(payload: PunchPayload) {
  return {
    action_type: payload.action_type,
    results: payload.employee_ids!.map((id) => ({
      employee: { id, name: `Employee ${id}` },
      status: id === 40 ? 'rejected' : 'accepted',
      code: id === 40 ? 'already_clocked_in' : 'clocked_in',
      message: id === 40 ? 'Already clocked in.' : 'Clocked in.',
      session_id: null,
      punch_id: null,
      processed_at: null,
    })),
  };
}

beforeEach(() => {
  mockClient = null;
  mockManagers = [];
  mockPunch.mockReset();
  mockSubmit.mockReset();
  mockManages = true;
});

it('refuses a LeadHand on a job they do not manage', async () => {
  mockUser = makeUser('leadhand');
  mockManages = false;
  await render(<CrewScreen />);
  expect(screen.getByText(/Only the Crew Leader who manages this job/)).toBeTruthy();
  expect(screen.queryByTestId('crew-clock-in')).toBeNull();
});

it('refuses Employees', async () => {
  mockUser = makeUser('worker');
  await render(<CrewScreen />);
  expect(screen.queryByTestId('crew-clock-in')).toBeNull();
});

it('lets a LeadHand group-punch selected employees through the outbox, with per-employee results', async () => {
  mockUser = makeUser('leadhand');
  mockPunch.mockImplementation(async ([payload]: PunchPayload[]) => [
    { kind: 'accepted', payload, result: batchFor(payload!) },
  ]);
  await render(<CrewScreen />);

  await fireEvent.press(screen.getByTestId('crew-30'));
  await fireEvent.press(screen.getByTestId('crew-40'));
  await fireEvent.press(screen.getByTestId('crew-clock-in'));

  await waitFor(() => expect(mockPunch).toHaveBeenCalled());
  const [[payload]] = mockPunch.mock.calls[0] as [PunchPayload[]];
  expect(payload).toMatchObject({ action_type: 'clock_in', job_id: 1, employee_ids: [30, 40] });
  expect(payload!.reason).toBeUndefined();
  expect(mockSubmit).not.toHaveBeenCalled();
  expect(await screen.findByText('Clock-in: 1 of 2 accepted')).toBeTruthy();
  expect(screen.getByText('✕ Employee 40: Already clocked in.')).toBeTruthy();
});

it('tells a LeadHand an offline group punch was saved', async () => {
  mockUser = makeUser('leadhand');
  mockPunch.mockImplementation(async ([payload]: PunchPayload[]) => [
    { kind: 'queued', payload, reason: 'offline' },
  ]);
  await render(<CrewScreen />);
  await fireEvent.press(screen.getByTestId('crew-30'));
  await fireEvent.press(screen.getByTestId('crew-clock-out'));
  await fireEvent.press(screen.getByTestId('travel-30'));
  expect(await screen.findByTestId('crew-result')).toHaveTextContent(/Saved on this phone for 1/);
  expect((mockPunch.mock.calls[0] as [PunchPayload[]])[0][0]!.travel_minutes).toBe(30);
});

it('keeps Manager group punches online-only and retries with the same event id (M7)', async () => {
  mockUser = makeUser('manager');
  mockSubmit.mockRejectedValueOnce(new NetworkError());
  mockSubmit.mockImplementationOnce(async (payload: PunchPayload) => batchFor(payload));
  await render(<CrewScreen />);

  await fireEvent.changeText(screen.getByLabelText('Reason (optional)'), 'Phone was dead');
  await fireEvent.press(screen.getByTestId('crew-30'));
  await fireEvent.press(screen.getByTestId('crew-clock-in'));

  expect(await screen.findByTestId('crew-result')).toHaveTextContent(/need a connection/);
  expect(mockPunch).not.toHaveBeenCalled();

  await fireEvent.press(screen.getByTestId('crew-retry'));
  await waitFor(() => expect(mockSubmit).toHaveBeenCalledTimes(2));
  const [first, second] = mockSubmit.mock.calls.map(([p]) => p as PunchPayload);
  expect(second).toEqual(first);
  expect(first).toMatchObject({ employee_ids: [30], reason: 'Phone was dead' });
  expect(await screen.findByText('Clock-in: 1 of 1 accepted')).toBeTruthy();
});

async function renderScreen() {
  await render(<CrewScreen />);
}

describe('finishing crew workdays', () => {
  it('requires an explicit lunch for each employee and sends them individually', async () => {
    mockUser = makeUser('leadhand');
    mockPunch.mockImplementation(async ([payload]: PunchPayload[]) => [
      { kind: 'queued', payload, reason: 'offline' },
    ]);
    await renderScreen();
    await fireEvent.press(screen.getByTestId('crew-30'));
    await fireEvent.press(screen.getByTestId('crew-40')); // no app account
    await fireEvent.press(screen.getByTestId('crew-finish-workday'));

    // Travel first, one answer for the group; the lunch panel appears after it.
    expect(screen.queryByTestId('crew-finish-confirm')).toBeNull();
    expect(screen.getByText(/One answer for the 2 people selected/)).toBeTruthy();
    await fireEvent.press(screen.getByTestId('travel-45'));

    // Nothing preselected: confirming is impossible until everyone has a choice.
    expect(screen.getByText('Choose a lunch for everyone')).toBeTruthy();
    await fireEvent.press(screen.getByTestId('crew-finish-confirm'));
    expect(mockPunch).not.toHaveBeenCalled();

    // Bulk fill, then change one person.
    await fireEvent.press(screen.getByText('All paid'));
    await fireEvent.press(screen.getByTestId('lunch-40-unpaid'));
    await fireEvent.press(screen.getByTestId('crew-finish-confirm'));

    await waitFor(() => expect(mockPunch).toHaveBeenCalled());
    const [[payload]] = mockPunch.mock.calls[0] as [PunchPayload[]];
    expect(payload).toMatchObject({
      action_type: 'clock_out',
      employee_ids: [30, 40],
      travel_minutes: 45,
      finish_workday: {
        employees: [
          { employee_id: 30, lunch: 'paid' },
          { employee_id: 40, lunch: 'unpaid' },
        ],
      },
    });
  });

  it('a crew clock-out for a job move never finishes anyone', async () => {
    mockUser = makeUser('leadhand');
    mockPunch.mockImplementation(async ([payload]: PunchPayload[]) => [
      { kind: 'queued', payload, reason: 'offline' },
    ]);
    await renderScreen();
    await fireEvent.press(screen.getByTestId('crew-30'));
    await fireEvent.press(screen.getByTestId('crew-clock-out'));
    await fireEvent.press(screen.getByTestId('travel-0'));

    await waitFor(() => expect(mockPunch).toHaveBeenCalled());
    const [[payload]] = mockPunch.mock.calls[0] as [PunchPayload[]];
    expect(payload!.finish_workday).toBeUndefined();
    expect(payload!.travel_minutes).toBe(0);
  });

  it('cancelling the travel question records nothing', async () => {
    mockUser = makeUser('leadhand');
    await renderScreen();
    await fireEvent.press(screen.getByTestId('crew-30'));
    await fireEvent.press(screen.getByTestId('crew-clock-out'));
    await fireEvent.press(screen.getByTestId('travel-cancel'));

    expect(screen.queryByTestId('travel-question')).toBeNull();
    expect(mockPunch).not.toHaveBeenCalled();
  });

  it('group clock-ins never ask about travel', async () => {
    mockUser = makeUser('leadhand');
    mockPunch.mockImplementation(async ([payload]: PunchPayload[]) => [
      { kind: 'queued', payload, reason: 'offline' },
    ]);
    await renderScreen();
    await fireEvent.press(screen.getByTestId('crew-30'));
    await fireEvent.press(screen.getByTestId('crew-clock-in'));

    await waitFor(() => expect(mockPunch).toHaveBeenCalled());
    expect(screen.queryByTestId('travel-question')).toBeNull();
    expect((mockPunch.mock.calls[0] as [PunchPayload[]])[0][0]!.travel_minutes).toBeUndefined();
  });

  it('Managers finish online-only with per-employee lunches', async () => {
    mockUser = makeUser('manager');
    mockSubmit.mockImplementation(async (payload: PunchPayload) => batchFor(payload));
    await renderScreen();
    await fireEvent.press(screen.getByTestId('crew-30'));
    await fireEvent.press(screen.getByTestId('crew-finish-workday'));
    await fireEvent.press(screen.getByTestId('travel-90'));
    await fireEvent.press(screen.getByTestId('lunch-30-unpaid'));
    await fireEvent.press(screen.getByTestId('crew-finish-confirm'));

    await waitFor(() => expect(mockSubmit).toHaveBeenCalled());
    expect(mockSubmit.mock.calls[0]![0]).toMatchObject({
      travel_minutes: 90,
      finish_workday: { employees: [{ employee_id: 30, lunch: 'unpaid' }] },
    });
    expect(mockPunch).not.toHaveBeenCalled();
  });
});

describe('the Client Manager question for a group clock-in', () => {
  const ACME = { id: 3, name: 'Acme Construction', uses_client_managers: true };
  const acceptAll = async ([payload]: PunchPayload[]) => [
    { kind: 'accepted', payload, result: batchFor(payload!) },
  ];

  beforeEach(() => {
    mockClient = ACME;
    mockManagers = [
      { id: 9, name: 'Jane Smith' },
      { id: 10, name: 'Will Moodie' },
    ];
    mockUser = makeUser('leadhand');
    mockPunch.mockImplementation(acceptAll);
  });

  it('asks once for the whole group, before the clock-in is sent', async () => {
    await render(<CrewScreen />);
    await fireEvent.press(screen.getByTestId('crew-30'));
    await fireEvent.press(screen.getByTestId('crew-40'));
    await fireEvent.press(screen.getByTestId('crew-clock-in'));

    expect(await screen.findByTestId('client-manager-question')).toBeTruthy();
    expect(screen.getByText(/One answer for the 2 people selected/)).toBeTruthy();
    expect(mockPunch).not.toHaveBeenCalled();

    await fireEvent.press(screen.getByTestId('client-manager-10'));

    await waitFor(() => expect(mockPunch).toHaveBeenCalledTimes(1));
    const [[payload]] = mockPunch.mock.calls[0] as [PunchPayload[]];
    expect(payload).toMatchObject({
      action_type: 'clock_in',
      employee_ids: [30, 40],
      client_manager_id: 10,
    });
  });

  it('sends "Not sure" as an explicit null for the group', async () => {
    await render(<CrewScreen />);
    await fireEvent.press(screen.getByTestId('crew-30'));
    await fireEvent.press(screen.getByTestId('crew-clock-in'));
    await fireEvent.press(await screen.findByTestId('client-manager-not-sure'));

    await waitFor(() => expect(mockPunch).toHaveBeenCalledTimes(1));
    const [[payload]] = mockPunch.mock.calls[0] as [PunchPayload[]];
    expect(payload!.client_manager_id).toBeNull();
  });

  it('records nothing when the question is cancelled', async () => {
    await render(<CrewScreen />);
    await fireEvent.press(screen.getByTestId('crew-30'));
    await fireEvent.press(screen.getByTestId('crew-clock-in'));
    await fireEvent.press(await screen.findByTestId('client-manager-cancel'));
    expect(mockPunch).not.toHaveBeenCalled();
  });

  it('asks nothing for a client that does not use Client Managers', async () => {
    mockClient = { ...ACME, uses_client_managers: false };
    await render(<CrewScreen />);
    await fireEvent.press(screen.getByTestId('crew-30'));
    await fireEvent.press(screen.getByTestId('crew-clock-in'));

    await waitFor(() => expect(mockPunch).toHaveBeenCalledTimes(1));
    expect(screen.queryByTestId('client-manager-question')).toBeNull();
    const [[payload]] = mockPunch.mock.calls[0] as [PunchPayload[]];
    expect('client_manager_id' in payload!).toBe(false);
  });

  it('never asks at clock-out', async () => {
    await render(<CrewScreen />);
    await fireEvent.press(screen.getByTestId('crew-30'));
    await fireEvent.press(screen.getByTestId('crew-clock-out'));
    await fireEvent.press(screen.getByTestId('travel-30'));

    await waitFor(() => expect(mockPunch).toHaveBeenCalledTimes(1));
    expect(screen.queryByTestId('client-manager-question')).toBeNull();
    const [[payload]] = mockPunch.mock.calls[0] as [PunchPayload[]];
    expect('client_manager_id' in payload!).toBe(false);
  });

  it('asks a Manager too, and keeps the choice when the online-only punch is retried', async () => {
    mockUser = makeUser('manager');
    mockSubmit.mockRejectedValueOnce(new NetworkError());
    mockSubmit.mockImplementationOnce(async (payload: PunchPayload) => batchFor(payload));
    await render(<CrewScreen />);
    await fireEvent.press(screen.getByTestId('crew-30'));
    await fireEvent.press(screen.getByTestId('crew-clock-in'));
    await fireEvent.press(await screen.findByTestId('client-manager-9'));

    await fireEvent.press(await screen.findByTestId('crew-retry'));
    await waitFor(() => expect(mockSubmit).toHaveBeenCalledTimes(2));
    const [first, second] = mockSubmit.mock.calls.map(([p]) => p as PunchPayload);
    expect(second).toEqual(first);
    expect(first!.client_manager_id).toBe(9);
  });
});
