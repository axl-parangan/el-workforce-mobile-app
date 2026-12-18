import { fireEvent, render, screen, waitFor } from '@testing-library/react-native';
import { Alert } from 'react-native';

import type { CurrentUser } from '@/features/auth/schemas';
import { makeAssignment, makeJob, makeUser } from '@/test-utils/fixtures';

import type { AttendanceView } from '../attendance-state';
import type { PunchPayload } from '../punch-events';
import type { PunchOutcome } from '../punch-service';
import { looksStuck, TimeScreen } from './time-screen';

let mockUser: CurrentUser;
let mockView: AttendanceView;
let mockAssignments = [makeAssignment(1), makeAssignment(2)];
const mockJobs = [makeJob({ id: 1 }), makeJob({ id: 2 })];
const mockPunch = jest.fn<Promise<PunchOutcome[]>, [PunchPayload[]]>();
const mockPush = jest.fn();
let mockRecent: { data?: unknown; isPending: boolean; isSuccess: boolean; error: null };
let mockWeek: { data?: unknown };

jest.mock('@/features/auth/auth-provider', () => ({ useAuth: () => ({ user: mockUser }) }));
jest.mock('@/lib/location', () => ({
  capturePunchLocation: async () => ({ status: 'unavailable', reason: 'permission_denied' }),
}));
jest.mock('@/lib/ids', () => {
  let n = 0;
  return { newClientId: () => `event-${++n}` };
});
jest.mock('@/features/jobs/hooks', () => ({
  useMyAssignments: () => ({
    data: { data: mockAssignments, fetchedAt: new Date().toISOString(), fromCache: false },
    isPending: false,
    isSuccess: true,
    refetch: jest.fn(),
  }),
  useAssignedJobs: () => ({
    data: { data: mockJobs, fetchedAt: new Date().toISOString(), fromCache: false },
    refetch: jest.fn(),
  }),
}));
jest.mock('../hooks', () => ({
  ...jest.requireActual('../hooks'),
  useAttendanceView: () => ({
    view: mockView,
    status: { data: undefined, refetch: jest.fn(), isRefetching: false, error: null },
    ready: true,
  }),
  usePunch: () => mockPunch,
  useMySessions: () => mockRecent,
  useWeekSessions: () => mockWeek,
}));
jest.mock('expo-router', () => ({ useRouter: () => ({ push: mockPush }) }));
jest.mock('../components/sync-status', () => ({ SyncStatus: () => null }));

function accept(payload: PunchPayload): PunchOutcome {
  return { kind: 'accepted', payload, result: {} as never };
}

let alertSpy: jest.SpyInstance;
beforeEach(() => {
  mockRecent = { data: undefined, isPending: false, isSuccess: true, error: null };
  mockWeek = { data: undefined };
  mockUser = makeUser('worker');
  mockView = { open: null, provisional: false, finished: null };
  mockAssignments = [makeAssignment(1), makeAssignment(2)];
  mockPunch.mockReset();
  mockPunch.mockImplementation(async (payloads) => payloads.map(accept));
  // Confirm every dialog by pressing its last button.
  alertSpy = jest
    .spyOn(Alert, 'alert')
    .mockImplementation((_title, _message, buttons) => buttons?.at(-1)?.onPress?.());
});
afterEach(() => alertSpy.mockRestore());

async function answerTravel(testID: string) {
  await fireEvent.press(await screen.findByTestId(testID));
}

it('explains when the account has no employee record', async () => {
  mockUser = makeUser('worker', { employee: null });
  await render(<TimeScreen />);
  expect(screen.getByText(/No employee record is linked/)).toBeTruthy();
});

it('clocks in to an assigned job', async () => {
  await render(<TimeScreen />);
  expect(screen.getByText('Not clocked in')).toBeTruthy();

  await fireEvent.press(screen.getByTestId('clock-in-2'));

  await waitFor(() => expect(mockPunch).toHaveBeenCalledTimes(1));
  const [payloads] = mockPunch.mock.calls[0]!;
  expect(payloads).toEqual([
    expect.objectContaining({ action_type: 'clock_in', job_id: 2, location: null }),
  ]);
  expect(payloads[0]!.employee_ids).toBeUndefined();
  expect(await screen.findByTestId('punch-notice')).toHaveTextContent(/Clocked in to J-2/);
  expect(alertSpy).not.toHaveBeenCalled();
});

it('says when a punch was saved offline', async () => {
  mockPunch.mockImplementation(async (payloads) =>
    payloads.map((payload) => ({ kind: 'queued', payload, reason: 'offline' })),
  );
  await render(<TimeScreen />);
  await fireEvent.press(screen.getByTestId('clock-in-1'));
  expect(await screen.findByTestId('punch-notice')).toHaveTextContent(/Saved on this phone/);
});

it('asks for confirmation when cached data predicts a rejection, but does not block (M6)', async () => {
  mockAssignments = [makeAssignment(1, { start_date: '2999-01-01' })];
  await render(<TimeScreen />);
  await fireEvent.press(screen.getByTestId('clock-in-1'));

  await waitFor(() => expect(mockPunch).toHaveBeenCalled());
  expect(alertSpy).toHaveBeenCalledWith(
    'Clock in anyway?',
    expect.stringContaining('Your assignment starts on 2999-01-01.'),
    expect.any(Array),
  );
});

it('does not clock in when the warning is cancelled', async () => {
  mockAssignments = [makeAssignment(1, { start_date: '2999-01-01' })];
  alertSpy.mockImplementation((_t, _m, buttons) => buttons?.[0]?.onPress?.());
  await render(<TimeScreen />);
  await fireEvent.press(screen.getByTestId('clock-in-1'));
  expect(mockPunch).not.toHaveBeenCalled();
});

it('switches jobs with one timestamp, clock-out first', async () => {
  mockView = {
    open: { jobId: 1, since: '2026-03-10T07:00:00-04:00', sessionId: 5 },
    provisional: false,
    finished: null,
  };
  await render(<TimeScreen />);
  expect(screen.getByText('Clocked in')).toBeTruthy();

  await fireEvent.press(screen.getByTestId('switch-2'));
  await answerTravel('travel-15');

  await waitFor(() => expect(mockPunch).toHaveBeenCalledTimes(1));
  const [[out, into]] = mockPunch.mock.calls[0]! as [PunchPayload[]];
  expect(out).toMatchObject({ action_type: 'clock_out', job_id: 1, travel_minutes: 15 });
  expect(into!.travel_minutes).toBeUndefined(); // never on a clock-in
  expect(into).toMatchObject({ action_type: 'clock_in', job_id: 2 });
  expect(out!.captured_at).toBe(into!.captured_at);
  expect(out!.event_id).not.toBe(into!.event_id);
  expect(await screen.findByTestId('punch-notice')).toHaveTextContent(/Moved from J-1/);
});

it('offers a manual clock-back-in when the new job refuses the clock-in (M8)', async () => {
  mockView = {
    open: { jobId: 1, since: '2026-03-10T07:00:00-04:00', sessionId: 5 },
    provisional: false,
    finished: null,
  };
  mockPunch.mockImplementationOnce(async ([out, into]) => {
    mockView = { open: null, provisional: false, finished: null };
    return [
      accept(out!),
      {
        kind: 'rejected',
        payload: into!,
        code: 'job_not_active',
        message: 'The job is not active.',
        result: null,
      },
    ];
  });
  const { rerender } = await render(<TimeScreen />);
  await fireEvent.press(screen.getByTestId('switch-2'));
  await answerTravel('travel-0');

  expect(await screen.findByTestId('punch-notice')).toHaveTextContent(
    /Clocked out of J-1 · Job 1 at .*, but the clock-in at J-2 · Job 2 was refused: The job is not active\./,
  );
  await rerender(<TimeScreen />);
  // Nothing was reversed automatically: only one punch call so far.
  expect(mockPunch).toHaveBeenCalledTimes(1);

  await fireEvent.press(screen.getByTestId('clock-back-in'));
  await waitFor(() => expect(mockPunch).toHaveBeenCalledTimes(2));
  expect(mockPunch.mock.calls[1]![0]).toEqual([
    expect.objectContaining({ action_type: 'clock_in', job_id: 1 }),
  ]);
});

it('clocks out of the open session’s job', async () => {
  mockView = {
    open: { jobId: 2, since: '2026-03-10T07:00:00-04:00', sessionId: null },
    provisional: true,
    finished: null,
  };
  await render(<TimeScreen />);
  expect(screen.getByText(/not sent yet/)).toBeTruthy();

  await fireEvent.press(screen.getByTestId('clock-out'));
  await answerTravel('travel-45');
  await waitFor(() => expect(mockPunch).toHaveBeenCalled());
  expect(mockPunch.mock.calls[0]![0]).toEqual([
    expect.objectContaining({ action_type: 'clock_out', job_id: 2, travel_minutes: 45 }),
  ]);
});

describe('travel time', () => {
  const openOnJob1 = {
    open: { jobId: 1, since: '2026-03-10T07:00:00-04:00', sessionId: 5 },
    provisional: false,
    finished: null,
  };

  it('offers the presets and Other, with nothing preselected', async () => {
    mockView = openOnJob1;
    await render(<TimeScreen />);
    expect(screen.queryByTestId('travel-question')).toBeNull();

    await fireEvent.press(screen.getByTestId('clock-out'));

    expect(await screen.findByText(/How long did the travel to J-1 · Job 1 take\?/)).toBeTruthy();
    for (const id of [0, 15, 30, 45, 60, 90, 120]) {
      expect(screen.getByTestId(`travel-${id}`)).toBeTruthy();
    }
    expect(screen.getByText('None')).toBeTruthy();
    expect(screen.getByText('1 h 30')).toBeTruthy();
    expect(screen.getByTestId('travel-other')).toBeTruthy();
    expect(mockPunch).not.toHaveBeenCalled(); // no answer, no punch
  });

  it('records nothing when the travel question is cancelled', async () => {
    mockView = openOnJob1;
    await render(<TimeScreen />);
    await fireEvent.press(screen.getByTestId('finish-workday'));
    await answerTravel('travel-cancel');

    expect(alertSpy).not.toHaveBeenCalled(); // no lunch question either
    expect(mockPunch).not.toHaveBeenCalled();
    expect(screen.queryByTestId('travel-question')).toBeNull();
  });

  it('takes Other in 5-minute steps', async () => {
    mockView = openOnJob1;
    await render(<TimeScreen />);
    await fireEvent.press(screen.getByTestId('clock-out'));
    await answerTravel('travel-other');

    await fireEvent.changeText(screen.getByTestId('travel-other-minutes'), '37');
    await fireEvent.press(screen.getByTestId('travel-other-confirm'));
    expect(screen.getByText('Use steps of 5 minutes.')).toBeTruthy();
    expect(mockPunch).not.toHaveBeenCalled();

    await fireEvent.changeText(screen.getByTestId('travel-other-minutes'), '135');
    await fireEvent.press(screen.getByTestId('travel-other-confirm'));
    await waitFor(() => expect(mockPunch).toHaveBeenCalledTimes(1));
    expect(mockPunch.mock.calls[0]![0][0]!.travel_minutes).toBe(135);
  });
});

describe('finishing the workday', () => {
  const openOnJob1 = {
    open: { jobId: 1, since: '2026-03-10T07:00:00-04:00', sessionId: 5 },
    provisional: false,
    finished: null,
  };

  it('asks about lunch, with no default, and sends the explicit choice', async () => {
    mockView = openOnJob1;
    await render(<TimeScreen />);
    await fireEvent.press(screen.getByTestId('finish-workday'));
    // Travel comes first: the lunch question is not asked until it is answered.
    expect(alertSpy).not.toHaveBeenCalled();
    await answerTravel('travel-60');

    await waitFor(() => expect(mockPunch).toHaveBeenCalledTimes(1));
    const [title, message, buttons] = alertSpy.mock.calls[0]!;
    expect(title).toBe('Finish your workday?');
    expect(message).toBe('Was your lunch paid or unpaid?');
    expect((buttons as { text: string }[]).map((b) => b.text)).toEqual([
      'Cancel',
      'Unpaid lunch',
      'Paid lunch',
    ]);
    expect(mockPunch.mock.calls[0]![0]).toEqual([
      expect.objectContaining({
        action_type: 'clock_out',
        job_id: 1,
        travel_minutes: 60,
        finish_workday: { lunch: 'paid' },
      }),
    ]);
    expect(await screen.findByTestId('punch-notice')).toHaveTextContent(
      /finished your workday \(paid lunch\)/,
    );
  });

  it('records an unpaid lunch', async () => {
    mockView = openOnJob1;
    alertSpy.mockImplementation((_t, _m, buttons) => buttons?.[1]?.onPress?.());
    await render(<TimeScreen />);
    await fireEvent.press(screen.getByTestId('finish-workday'));
    await answerTravel('travel-0');
    await waitFor(() => expect(mockPunch).toHaveBeenCalled());
    expect(mockPunch.mock.calls[0]![0][0]!.finish_workday).toEqual({ lunch: 'unpaid' });
  });

  it('records nothing when the lunch question is cancelled', async () => {
    mockView = openOnJob1;
    alertSpy.mockImplementation((_t, _m, buttons) => buttons?.[0]?.onPress?.());
    await render(<TimeScreen />);
    await fireEvent.press(screen.getByTestId('finish-workday'));
    await answerTravel('travel-30');
    await waitFor(() => expect(alertSpy).toHaveBeenCalled());
    expect(mockPunch).not.toHaveBeenCalled();
  });

  it('never asks about lunch when clocking out of one job or switching', async () => {
    mockView = openOnJob1;
    await render(<TimeScreen />);

    await fireEvent.press(screen.getByTestId('clock-out'));
    await answerTravel('travel-0');
    await waitFor(() => expect(mockPunch).toHaveBeenCalledTimes(1));
    expect(mockPunch.mock.calls[0]![0][0]!.finish_workday).toBeUndefined();
    expect(alertSpy).not.toHaveBeenCalled();

    await fireEvent.press(screen.getByTestId('switch-2'));
    await answerTravel('travel-0');
    await waitFor(() => expect(mockPunch).toHaveBeenCalledTimes(2));
    const titles = alertSpy.mock.calls.map(([title]) => title);
    expect(titles).not.toContain('Finish your workday?');
    expect(mockPunch.mock.calls[1]![0].every((p) => p.finish_workday === undefined)).toBe(true);
  });

  it('shows a finished day and offers no clock-in', async () => {
    mockView = {
      open: null,
      provisional: true,
      finished: {
        workDate: '2026-03-10',
        lunch: 'unpaid',
        at: '2026-03-10T17:00:00-04:00',
        provisional: true,
      },
    };
    await render(<TimeScreen />);

    expect(screen.getByText('Workday finished')).toBeTruthy();
    expect(screen.getByTestId('workday-finished')).toHaveTextContent(
      'Finished at 17:00 · Unpaid lunch · not sent yet',
    );
    expect(screen.queryByTestId('clock-in-1')).toBeNull();
    expect(screen.queryByTestId('clock-in-2')).toBeNull();
  });
});

describe('Time Log summary', () => {
  function session(id: number, workDate: string, seconds: number | null) {
    return {
      id,
      work_date: workDate,
      job: { id: 1, job_number: 'J-1', name: 'Job 1' },
      duration_seconds: seconds,
    };
  }

  it('shows a live elapsed time computed from the real clock-in', async () => {
    const since = new Date(Date.now() - (3600 + 125) * 1000).toISOString();
    mockView = { open: { jobId: 1, since, sessionId: 5 }, provisional: false, finished: null };
    await render(<TimeScreen />);

    expect(screen.getByTestId('today-card')).toHaveTextContent(/· 1:02:0\d/);
  });

  it('lists recent entries from the server and links to history', async () => {
    mockRecent = {
      data: {
        data: {
          count: 2,
          next: null,
          previous: null,
          results: [session(7, '2026-11-20', 8 * 3600), session(6, '2026-11-19', 27000)],
        },
      },
      isPending: false,
      isSuccess: true,
      error: null,
    };
    await render(<TimeScreen />);

    expect(screen.getByTestId('recent-7')).toHaveTextContent(
      /Friday · 2026-11-20.*J-1 · Job 1.*8\.0 h/,
    );
    expect(screen.getByTestId('recent-6')).toHaveTextContent(/7\.5 h/);
    await fireEvent.press(screen.getByTestId('recent-7'));
    expect(mockPush).toHaveBeenLastCalledWith('/worker/history/7');
    await fireEvent.press(screen.getByTestId('see-all-history'));
    expect(mockPush).toHaveBeenLastCalledWith('/worker/history');
  });

  it('totals this week’s actual hours, and shows a dash until they load', async () => {
    await render(<TimeScreen />);
    expect(screen.getByTestId('week-hours')).toHaveTextContent('—');

    mockWeek = {
      data: { data: [session(1, '2026-11-16', 8 * 3600), session(2, '2026-11-17', 3600 + 1800)] },
    };
    await render(<TimeScreen />);
    expect(screen.getByTestId('week-hours')).toHaveTextContent('9.5 h');
  });
});

// --- The stuck open-session state (ADR 013) ---------------------------------------------------

describe('a session that looks forgotten', () => {
  const daysAgo = (days: number) => new Date(Date.now() - days * 86400000).toISOString();

  it('is stuck when it started on an earlier work date, or has run over 16 hours', () => {
    const now = Date.parse('2026-12-09T20:00:00Z');
    expect(looksStuck('2026-12-08T13:00:00Z', now, '2026-12-09')).toBe(true); // yesterday
    expect(looksStuck('2026-12-09T14:00:00Z', now, '2026-12-09')).toBe(false); // 6 h today
    expect(looksStuck('2026-12-09T03:00:00Z', now, '2026-12-09')).toBe(true); // 17 h
    expect(looksStuck('', now, '2026-12-09')).toBe(false);
  });

  it('offers to request a correction, and opens the form for that session', async () => {
    mockView = {
      open: { jobId: 1, since: daysAgo(2), sessionId: 5 },
      provisional: false,
      finished: null,
    };
    await render(<TimeScreen />);

    expect(screen.getByTestId('stuck-session')).toHaveTextContent(/Forgot to clock out\?/);
    await fireEvent.press(screen.getByTestId('stuck-request-correction'));
    expect(mockPush).toHaveBeenLastCalledWith('/worker/history/correct?sessionId=5');
  });

  it('is not shown for a normal session today', async () => {
    const since = new Date(Date.now() - 3600 * 1000).toISOString();
    mockView = { open: { jobId: 1, since, sessionId: 5 }, provisional: false, finished: null };
    await render(<TimeScreen />);
    expect(screen.queryByTestId('stuck-session')).toBeNull();
  });

  it('waits for the clock-in to reach the server before it can be corrected', async () => {
    mockView = {
      open: { jobId: 1, since: daysAgo(2), sessionId: null },
      provisional: true,
      finished: null,
    };
    await render(<TimeScreen />);
    expect(screen.getByTestId('stuck-session')).toHaveTextContent(/has not reached the server yet/);
    expect(screen.queryByTestId('stuck-request-correction')).toBeNull();
  });
});

// --- The Client Manager question (ADR 012, Phase 4 revised) -----------------------------------

const ACME = { id: 3, name: 'Acme Construction', uses_client_managers: true };
const JANE = { id: 9, name: 'Jane Smith' };
const WILL = { id: 10, name: 'Will Moodie' };

function withManagers(jobId: number, managers = [JANE, WILL], client = ACME) {
  const base = makeAssignment(jobId);
  return { ...base, job: { ...base.job, client, client_managers: managers } };
}

describe('the Client Manager question at clock-in', () => {
  it('asks before clocking in when the client uses Client Managers, and sends the choice', async () => {
    mockAssignments = [withManagers(1), makeAssignment(2)];
    await render(<TimeScreen />);

    await fireEvent.press(screen.getByTestId('clock-in-1'));

    expect(await screen.findByTestId('client-manager-question')).toBeTruthy();
    expect(screen.getByText('Which Client Manager is this for? (J-1 · Job 1)')).toBeTruthy();
    expect(screen.getByText('Jane Smith')).toBeTruthy();
    expect(screen.getByText('Will Moodie')).toBeTruthy();
    expect(screen.getByText('Not sure')).toBeTruthy();
    expect(mockPunch).not.toHaveBeenCalled(); // an answer is required first (D1)

    await fireEvent.press(screen.getByTestId('client-manager-10'));

    await waitFor(() => expect(mockPunch).toHaveBeenCalledTimes(1));
    const [[payload]] = mockPunch.mock.calls[0] as [PunchPayload[]];
    expect(payload).toMatchObject({ action_type: 'clock_in', job_id: 1, client_manager_id: 10 });
  });

  it('sends "Not sure" as an explicit null', async () => {
    mockAssignments = [withManagers(1), makeAssignment(2)];
    await render(<TimeScreen />);
    await fireEvent.press(screen.getByTestId('clock-in-1'));
    await fireEvent.press(await screen.findByTestId('client-manager-not-sure'));

    await waitFor(() => expect(mockPunch).toHaveBeenCalledTimes(1));
    const [[payload]] = mockPunch.mock.calls[0] as [PunchPayload[]];
    expect('client_manager_id' in payload!).toBe(true);
    expect(payload!.client_manager_id).toBeNull();
  });

  it('preselects nothing, even with a single Client Manager', async () => {
    mockAssignments = [withManagers(1, [JANE]), makeAssignment(2)];
    await render(<TimeScreen />);
    await fireEvent.press(screen.getByTestId('clock-in-1'));

    expect(await screen.findByTestId('client-manager-9')).toBeTruthy();
    expect(screen.getByTestId('client-manager-not-sure')).toBeTruthy();
    expect(mockPunch).not.toHaveBeenCalled(); // the single name still has to be chosen
  });

  it('records nothing when the question is cancelled', async () => {
    mockAssignments = [withManagers(1), makeAssignment(2)];
    await render(<TimeScreen />);
    await fireEvent.press(screen.getByTestId('clock-in-1'));
    await fireEvent.press(await screen.findByTestId('client-manager-cancel'));

    expect(mockPunch).not.toHaveBeenCalled();
    expect(screen.queryByTestId('client-manager-question')).toBeNull();
  });

  it.each([
    [
      'a client that does not use Client Managers',
      withManagers(1, [JANE], { ...ACME, uses_client_managers: false }),
    ],
    ['a client with no active Client Manager', withManagers(1, [])],
    ['a job without a client', { ...makeAssignment(1) }],
  ])('asks nothing and sends nothing for %s', async (_name, assignment) => {
    mockAssignments = [assignment, makeAssignment(2)];
    await render(<TimeScreen />);

    await fireEvent.press(screen.getByTestId('clock-in-1'));

    await waitFor(() => expect(mockPunch).toHaveBeenCalledTimes(1));
    expect(screen.queryByTestId('client-manager-question')).toBeNull();
    const [[payload]] = mockPunch.mock.calls[0] as [PunchPayload[]];
    expect('client_manager_id' in payload!).toBe(false);
  });

  it('works from the cache when the phone is offline, and still sends a possibly stale choice', async () => {
    // The names come only from the cached assignment list; the punch is queued by usePunch.
    mockPunch.mockImplementation(async (payloads) =>
      payloads.map((payload) => ({ kind: 'queued', payload, reason: 'offline' })),
    );
    mockAssignments = [withManagers(1, [JANE]), makeAssignment(2)];
    await render(<TimeScreen />);
    await fireEvent.press(screen.getByTestId('clock-in-1'));
    await fireEvent.press(await screen.findByTestId('client-manager-9'));

    expect(await screen.findByTestId('punch-notice')).toHaveTextContent(/Saved on this phone/);
    const [[payload]] = mockPunch.mock.calls[0] as [PunchPayload[]];
    expect(payload!.client_manager_id).toBe(9); // sent even if Jane was deactivated meanwhile
  });

  it('asks for the new job’s Client Manager on the clock-in half of "Switch here" only', async () => {
    mockAssignments = [makeAssignment(1), withManagers(2)];
    mockView = {
      open: { jobId: 1, since: '2026-03-10T08:00:00-04:00', sessionId: 5 },
      provisional: false,
      finished: null,
    };
    await render(<TimeScreen />);

    await fireEvent.press(screen.getByTestId('switch-2'));
    await answerTravel('travel-30');
    expect(await screen.findByTestId('client-manager-question')).toBeTruthy();
    expect(screen.getByText('Which Client Manager is this for? (J-2 · Job 2)')).toBeTruthy();
    await fireEvent.press(screen.getByTestId('client-manager-9'));

    await waitFor(() => expect(mockPunch).toHaveBeenCalledTimes(1));
    const [[out, inn]] = mockPunch.mock.calls[0] as [PunchPayload[]];
    expect(out).toMatchObject({ action_type: 'clock_out', job_id: 1 });
    expect('client_manager_id' in out!).toBe(false);
    expect(inn).toMatchObject({ action_type: 'clock_in', job_id: 2, client_manager_id: 9 });
  });

  it('does not switch when the question is cancelled', async () => {
    mockAssignments = [makeAssignment(1), withManagers(2)];
    mockView = {
      open: { jobId: 1, since: '2026-03-10T08:00:00-04:00', sessionId: 5 },
      provisional: false,
      finished: null,
    };
    await render(<TimeScreen />);
    await fireEvent.press(screen.getByTestId('switch-2'));
    await answerTravel('travel-30');
    await fireEvent.press(await screen.findByTestId('client-manager-cancel'));
    expect(mockPunch).not.toHaveBeenCalled();
  });

  it('never asks at clock-out, whether finishing the workday or leaving one job', async () => {
    mockAssignments = [withManagers(1), makeAssignment(2)];
    mockView = {
      open: { jobId: 1, since: '2026-03-10T08:00:00-04:00', sessionId: 5 },
      provisional: false,
      finished: null,
    };
    await render(<TimeScreen />);

    await fireEvent.press(screen.getByTestId('finish-workday'));
    await answerTravel('travel-0');
    await waitFor(() => expect(mockPunch).toHaveBeenCalledTimes(1));

    expect(screen.queryByTestId('client-manager-question')).toBeNull();
    const [[payload]] = mockPunch.mock.calls[0] as [PunchPayload[]];
    expect(payload).toMatchObject({ action_type: 'clock_out' });
    expect('client_manager_id' in payload!).toBe(false);
  });
});
