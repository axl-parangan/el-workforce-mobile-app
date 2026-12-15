/**
 * Employee corrections (ADR 013): the request form, its rules, the travel question,
 * Toronto-time conversion, withdrawing, and online-only behaviour. The API client is
 * mocked at the HTTP layer so the paths and bodies the screen sends are checked.
 */
import { fireEvent, screen, waitFor } from '@testing-library/react-native';
import { Alert } from 'react-native';

import { ApiError } from '@/api/errors';
import type { CurrentUser } from '@/features/auth/schemas';
import type { Session } from '@/features/timekeeping/schemas';
import { makeUser } from '@/test-utils/fixtures';
import { renderWithQuery as render } from '@/test-utils/render';

import { SessionCorrections } from '../components/session-corrections';
import type { Correction } from '../schemas';
import { RequestCorrectionScreen } from './request-screen';

let mockUser: CurrentUser;
let mockOnline: boolean | undefined = true;
let mockSession: Session;
const mockRequest = jest.fn();
const mockBack = jest.fn();

jest.mock('@/features/auth/auth-provider', () => ({ useAuth: () => ({ user: mockUser }) }));
jest.mock('@/hooks/use-network-status', () => ({
  useNetworkStatus: () => ({ isOnline: mockOnline }),
}));
jest.mock('expo-router', () => ({
  Stack: { Screen: () => null },
  useLocalSearchParams: () => ({ sessionId: '5' }),
  useRouter: () => ({ back: mockBack, push: jest.fn() }),
}));
jest.mock('@/api/client', () => ({
  apiRequest: (path: string, options?: unknown) => mockRequest(path, options),
}));
jest.mock('@/features/timekeeping/hooks', () => ({
  useMySession: () => ({
    data: { data: mockSession, fetchedAt: new Date().toISOString(), fromCache: false },
    isPending: false,
    error: null,
  }),
}));

const REASON = 'Forgot to clock out at the site.';

function punch(at: string) {
  return {
    punch_id: 1,
    at,
    received_at: at,
    event_id: 'e',
    source: 'mobile_online',
    performed_by: null,
    location: {
      status: 'verified',
      flags: [],
      requires_review: false,
      latitude: null,
      longitude: null,
      accuracy_meters: null,
      distance_meters: null,
    },
  };
}

function makeSession(status: 'open' | 'closed', workDate = '2026-11-24'): Session {
  return {
    id: 5,
    employee: { id: 20, name: 'Demo worker' },
    job: { id: 1, job_number: 'J-1', name: 'Tower' },
    work_date: workDate,
    session_status: status,
    review_status: 'not_required',
    exception_flags: [],
    clock_in: punch(`${workDate}T08:00:00-05:00`),
    clock_out: status === 'closed' ? punch(`${workDate}T12:00:00-05:00`) : null,
    effective_clock_in_at: `${workDate}T08:00:00-05:00`,
    effective_clock_out_at: status === 'closed' ? `${workDate}T12:00:00-05:00` : null,
    corrected: false,
    has_pending_correction: false,
    corrections: [],
    duration_seconds: status === 'closed' ? 14400 : null,
    reviewed_by: null,
    reviewed_at: null,
    workday: null,
  } as unknown as Session;
}

let alertSpy: jest.SpyInstance;

beforeEach(() => {
  jest.clearAllMocks();
  mockUser = makeUser('worker');
  mockOnline = true;
  mockSession = makeSession('closed');
  mockRequest.mockResolvedValue({});
  alertSpy = jest
    .spyOn(Alert, 'alert')
    .mockImplementation((_t, _m, buttons) => buttons?.at(-1)?.onPress?.());
});
afterEach(() => alertSpy.mockRestore());

async function fill(hour: string, minute: string, reason = REASON) {
  await fireEvent.changeText(screen.getByTestId('correction-hour'), hour);
  await fireEvent.changeText(screen.getByTestId('correction-minute'), minute);
  await fireEvent.changeText(screen.getByTestId('correction-reason'), reason);
}

const sent = () => mockRequest.mock.calls.find(([path]) => String(path).endsWith('/corrections/'));

// --- Kinds -----------------------------------------------------------------------------------

it('offers the kinds that fit a closed session', async () => {
  await render(<RequestCorrectionScreen />);
  expect(screen.getByText('Clock-out time')).toBeTruthy();
  expect(screen.getByText('Clock-in time')).toBeTruthy();
  expect(screen.queryByText('Close the open session')).toBeNull();
});

it('offers the kinds that fit an open session', async () => {
  mockSession = makeSession('open');
  await render(<RequestCorrectionScreen />);
  expect(screen.getByText('Close the open session')).toBeTruthy();
  expect(screen.getByText('Clock-in time')).toBeTruthy();
  expect(screen.queryByText('Clock-out time')).toBeNull();
});

it('shows the original time next to the input, in Toronto time', async () => {
  await render(<RequestCorrectionScreen />);
  expect(screen.getByTestId('correction-original')).toHaveTextContent('Currently: Nov 24, 12:00');
  await fireEvent.press(screen.getByText('Clock-in time'));
  expect(screen.getByTestId('correction-original')).toHaveTextContent('Currently: Nov 24, 08:00');
});

// --- The date choice ----------------------------------------------------------------------------

it('fixes the date to the work date for a clock-in', async () => {
  await render(<RequestCorrectionScreen />);
  await fireEvent.press(screen.getByText('Clock-in time'));

  expect(screen.getByTestId('correction-date-fixed')).toHaveTextContent(/2026-11-24/);
  expect(screen.queryByText(/next day/)).toBeNull();
});

it('lets a clock-out be on the work date or the next day, and sends that day', async () => {
  await render(<RequestCorrectionScreen />);
  expect(screen.getByText('2026-11-24 (work date)')).toBeTruthy();
  await fireEvent.press(screen.getByText('2026-11-25 (next day)'));

  await fill('5', '30');
  expect(screen.getByTestId('correction-preview')).toHaveTextContent(
    'Will be recorded as Nov 25, 05:30 (Toronto).',
  );
  await fireEvent.press(screen.getByTestId('correction-submit'));

  await waitFor(() => expect(sent()).toBeTruthy());
  expect(sent()![1]).toMatchObject({
    method: 'POST',
    body: { kind: 'clock_out', requested_time: '2026-11-25T05:30:00-05:00', reason: REASON },
  });
});

// --- Sending and time conversion ----------------------------------------------------------------

it('sends a request to the session’s corrections endpoint and goes back', async () => {
  await render(<RequestCorrectionScreen />);
  await fill('13', '5', `  ${REASON}  `);
  await fireEvent.press(screen.getByTestId('correction-submit'));

  await waitFor(() => expect(mockBack).toHaveBeenCalled());
  expect(sent()![0]).toBe('/timekeeping/sessions/5/corrections/');
  expect(sent()![1].body).toEqual({
    kind: 'clock_out',
    requested_time: '2026-11-24T13:05:00-05:00',
    reason: REASON,
  });
  expect(sent()![1].body).not.toHaveProperty('travel_minutes');
});

it('uses summer time on a summer date', async () => {
  mockSession = makeSession('closed', '2026-07-15');
  await render(<RequestCorrectionScreen />);
  await fill('14', '0');
  await fireEvent.press(screen.getByTestId('correction-submit'));
  await waitFor(() => expect(sent()).toBeTruthy());
  expect(sent()![1].body.requested_time).toBe('2026-07-15T14:00:00-04:00');
});

it.each([
  ['the spring change', '2026-03-08', '3', '30', '2026-03-08T03:30:00-04:00'],
  ['the autumn change', '2026-11-01', '12', '30', '2026-11-01T12:30:00-05:00'],
  ['before the autumn change', '2026-11-01', '0', '30', '2026-11-01T00:30:00-04:00'],
])('uses the right offset on %s', async (_name, workDate, hour, minute, expected) => {
  mockSession = makeSession('closed', workDate);
  await render(<RequestCorrectionScreen />);
  await fill(hour, minute);
  await fireEvent.press(screen.getByTestId('correction-submit'));

  await waitFor(() => expect(sent()).toBeTruthy());
  expect(sent()![1].body.requested_time).toBe(expected);
});

it('refuses a time that does not exist when the clocks change', async () => {
  mockSession = makeSession('closed', '2026-03-08');
  await render(<RequestCorrectionScreen />);
  await fill('2', '30');
  await fireEvent.press(screen.getByTestId('correction-submit'));

  expect(
    await screen.findByText('That time does not exist on this date because the clocks change.'),
  ).toBeTruthy();
  expect(sent()).toBeUndefined();
});

it.each([
  ['25', '0'],
  ['8', '75'],
  ['', ''],
])('refuses the time %p:%p without asking the server', async (hour, minute) => {
  await render(<RequestCorrectionScreen />);
  await fill(hour, minute);
  await fireEvent.press(screen.getByTestId('correction-submit'));
  expect(sent()).toBeUndefined();
  expect(mockBack).not.toHaveBeenCalled();
});

// --- The reason ---------------------------------------------------------------------------------

it('counts the reason live and refuses fewer than 10 characters', async () => {
  await render(<RequestCorrectionScreen />);
  expect(screen.getByTestId('reason-hint')).toHaveTextContent(/^0 of 10 characters/);

  await fill('13', '0', 'too short');
  expect(screen.getByTestId('reason-hint')).toHaveTextContent(
    '9 of 10 characters (at least 1 more)',
  );
  await fireEvent.press(screen.getByTestId('correction-submit'));
  expect(await screen.findByText('Give a reason of at least 10 characters.')).toBeTruthy();
  expect(sent()).toBeUndefined();

  await fireEvent.changeText(screen.getByTestId('correction-reason'), 'long enough now');
  expect(screen.getByTestId('reason-hint')).toHaveTextContent('15 characters');
});

// --- Travel: only when closing an open session ---------------------------------------------------

it('does not ask about travel for a clock-in correction', async () => {
  await render(<RequestCorrectionScreen />);
  await fireEvent.press(screen.getByText('Clock-in time'));
  expect(screen.queryByTestId('correction-travel')).toBeNull();
});

// --- A clock-out correction: prefilled, with an optional travel answer ---------------------------

describe('a clock-out correction', () => {
  beforeEach(() => {
    mockSession = { ...makeSession('closed'), travel_minutes: 15 } as Session;
  });

  it('opens on the current clock-out, so the time can be left unchanged', async () => {
    await render(<RequestCorrectionScreen />);
    expect(screen.getByTestId('correction-hour').props.value).toBe('12');
    expect(screen.getByTestId('correction-minute').props.value).toBe('00');
    expect(screen.getByTestId('correction-preview')).toHaveTextContent(/Nov 24, 12:00/);
    expect(screen.getByTestId('correction-original')).toHaveTextContent('Currently: Nov 24, 12:00');
  });

  it('prefills an overnight clock-out with the next day', async () => {
    mockSession = {
      ...makeSession('closed'),
      effective_clock_out_at: '2026-11-25T02:30:00-05:00',
    } as Session;
    await render(<RequestCorrectionScreen />);
    expect(screen.getByTestId('correction-hour').props.value).toBe('2');
    expect(screen.getByTestId('correction-minute').props.value).toBe('30');
    expect(screen.getByTestId('correction-preview')).toHaveTextContent(/Nov 25, 02:30/);
  });

  it('shows the original travel next to the travel question, nothing preselected', async () => {
    await render(<RequestCorrectionScreen />);
    expect(screen.getByTestId('correction-travel-current')).toHaveTextContent(
      /Currently: 15 min\./,
    );
    expect(screen.getByTestId('correction-travel')).toHaveTextContent(
      'Not changing the travel time.',
    );
    await fireEvent.press(screen.getByTestId('correction-travel-choose'));
    expect(screen.getByTestId('travel-other')).toBeTruthy();
    for (const minutes of [0, 15, 30, 45, 60, 90, 120]) {
      expect(screen.getByTestId(`travel-${minutes}`)).toBeTruthy();
    }
  });

  it('says when the travel was never answered', async () => {
    mockSession = { ...makeSession('closed'), travel_minutes: null } as Session;
    await render(<RequestCorrectionScreen />);
    expect(screen.getByTestId('correction-travel-current')).toHaveTextContent(/not answered/);
  });

  it('sends a travel-only correction with the same time', async () => {
    await render(<RequestCorrectionScreen />);
    await fireEvent.changeText(screen.getByTestId('correction-reason'), REASON);
    await fireEvent.press(screen.getByTestId('correction-travel-choose'));
    await fireEvent.press(screen.getByTestId('travel-60'));
    await fireEvent.press(screen.getByTestId('correction-submit'));

    await waitFor(() => expect(sent()).toBeTruthy());
    expect(sent()![1].body).toEqual({
      kind: 'clock_out',
      requested_time: '2026-11-24T12:00:00-05:00',
      reason: REASON,
      travel_minutes: 60,
    });
  });

  it('sends a time-only correction without travel', async () => {
    await render(<RequestCorrectionScreen />);
    await fill('13', '30');
    await fireEvent.press(screen.getByTestId('correction-submit'));

    await waitFor(() => expect(sent()).toBeTruthy());
    expect(sent()![1].body).toEqual({
      kind: 'clock_out',
      requested_time: '2026-11-24T13:30:00-05:00',
      reason: REASON,
    });
  });

  it('sends the time and the travel together', async () => {
    await render(<RequestCorrectionScreen />);
    await fill('13', '30');
    await fireEvent.press(screen.getByTestId('correction-travel-choose'));
    await fireEvent.press(screen.getByTestId('travel-0'));
    await fireEvent.press(screen.getByTestId('correction-submit'));

    await waitFor(() => expect(sent()).toBeTruthy());
    expect(sent()![1].body).toMatchObject({
      requested_time: '2026-11-24T13:30:00-05:00',
      travel_minutes: 0,
    });
  });

  it('refuses when neither the time nor the travel would change', async () => {
    await render(<RequestCorrectionScreen />);
    await fireEvent.changeText(screen.getByTestId('correction-reason'), REASON);
    await fireEvent.press(screen.getByTestId('correction-submit'));
    expect(await screen.findByTestId('correction-nothing-changed')).toBeTruthy();

    // Choosing the travel already recorded is not a change either.
    await fireEvent.press(screen.getByTestId('correction-travel-choose'));
    await fireEvent.press(screen.getByTestId('travel-15'));
    await fireEvent.press(screen.getByTestId('correction-submit'));
    expect(screen.getByTestId('correction-nothing-changed')).toBeTruthy();
    expect(sent()).toBeUndefined();
  });

  it('clears the prefill and the travel answer when another kind is chosen', async () => {
    await render(<RequestCorrectionScreen />);
    await fireEvent.press(screen.getByTestId('correction-travel-choose'));
    await fireEvent.press(screen.getByTestId('travel-60'));
    await fireEvent.press(screen.getByText('Clock-in time'));

    expect(screen.getByTestId('correction-hour').props.value).toBe('');
    expect(screen.queryByTestId('correction-travel')).toBeNull();
    await fireEvent.press(screen.getByText('Clock-out time'));
    expect(screen.getByTestId('correction-hour').props.value).toBe('12');
    expect(screen.getByTestId('correction-travel')).toHaveTextContent(
      'Not changing the travel time.',
    );
  });
});

it('asks the travel question when closing an open session, with nothing preselected', async () => {
  mockSession = makeSession('open');
  await render(<RequestCorrectionScreen />);

  expect(screen.getByTestId('correction-travel')).toHaveTextContent(/^Not answered yet/);
  await fill('16', '0');
  await fireEvent.press(screen.getByTestId('correction-submit'));
  expect(await screen.findByText('Answer the travel question first.')).toBeTruthy();
  expect(sent()).toBeUndefined();

  await fireEvent.press(screen.getByTestId('correction-travel-choose'));
  for (const minutes of [0, 15, 30, 45, 60, 90, 120]) {
    expect(screen.getByTestId(`travel-${minutes}`)).toBeTruthy();
  }
  expect(screen.getByTestId('travel-other')).toBeTruthy();
  await fireEvent.press(screen.getByTestId('travel-45'));
  expect(screen.getByTestId('correction-travel')).toHaveTextContent('Travel: 45 min');

  await fireEvent.press(screen.getByTestId('correction-submit'));
  await waitFor(() => expect(sent()).toBeTruthy());
  expect(sent()![1].body).toEqual({
    kind: 'close_open_session',
    requested_time: '2026-11-24T16:00:00-05:00',
    reason: REASON,
    travel_minutes: 45,
  });
});

it('accepts "None" as a travel answer (0 minutes)', async () => {
  mockSession = makeSession('open');
  await render(<RequestCorrectionScreen />);
  await fill('16', '0');
  await fireEvent.press(screen.getByTestId('correction-travel-choose'));
  await fireEvent.press(screen.getByTestId('travel-0'));
  await fireEvent.press(screen.getByTestId('correction-submit'));
  await waitFor(() => expect(sent()).toBeTruthy());
  expect(sent()![1].body.travel_minutes).toBe(0);
});

// --- Server errors, in plain language ----------------------------------------------------------------

it('shows the server’s refusal in plain language', async () => {
  mockRequest.mockRejectedValue(new ApiError(409, 'correction_overlaps_session', 'overlap'));
  await render(<RequestCorrectionScreen />);
  await fill('13', '0');
  await fireEvent.press(screen.getByTestId('correction-submit'));

  expect(await screen.findByTestId('correction-error')).toHaveTextContent(
    "That time would overlap another of this employee's sessions. Choose a time that does not.",
  );
  expect(mockBack).not.toHaveBeenCalled();
});

// --- Online only ----------------------------------------------------------------------------------

it('is disabled offline, with the explanation, and sends nothing', async () => {
  mockOnline = false;
  await render(<RequestCorrectionScreen />);
  expect(screen.getByTestId('corrections-offline')).toHaveTextContent(
    'Corrections need an internet connection.',
  );
  expect(screen.getByTestId('correction-submit')).toBeDisabled();
  await fill('13', '0');
  await fireEvent.press(screen.getByTestId('correction-submit'));
  expect(sent()).toBeUndefined();
});

// --- Status on the session, and withdrawing ---------------------------------------------------------

function makeCorrection(overrides: Partial<Correction> = {}): Correction {
  return {
    id: 31,
    session_id: 5,
    kind: 'clock_out',
    original_time: '2026-11-24T12:00:00-05:00',
    requested_time: '2026-11-24T13:00:00-05:00',
    reason: REASON,
    travel_minutes: null,
    status: 'pending',
    requested_by: { id: mockUser.id, name: 'Demo worker' },
    decided_by: null,
    decided_at: null,
    decision_note: '',
    created_at: '2026-11-25T07:00:00-05:00',
    requested_after_seconds: 68400,
    ...overrides,
  };
}

it('shows each status, and the decider’s note for a rejection', async () => {
  await render(
    <SessionCorrections
      allowWithdraw
      corrections={[
        makeCorrection({ id: 4, status: 'pending' }),
        makeCorrection({
          id: 3,
          status: 'rejected',
          decided_by: { id: 6, name: 'Max Manager' },
          decision_note: 'You left at noon.',
        }),
        makeCorrection({ id: 2, status: 'approved' }),
        makeCorrection({ id: 1, status: 'withdrawn' }),
      ]}
    />,
  );

  expect(screen.getByText('Waiting for a decision')).toBeTruthy();
  expect(screen.getByText('Approved')).toBeTruthy();
  expect(screen.getByText('Rejected')).toBeTruthy();
  expect(screen.getByText('Withdrawn')).toBeTruthy();
  expect(screen.getByTestId('correction-3-note')).toHaveTextContent(
    'Max Manager: You left at noon.',
  );
  expect(screen.getByTestId('correction-4')).toHaveTextContent(
    /Clock-out time: Nov 24, 12:00 → Nov 24, 13:00/,
  );
});

it('withdraws a pending request after a confirmation', async () => {
  mockRequest.mockResolvedValue(makeCorrection({ status: 'withdrawn' }));
  await render(<SessionCorrections allowWithdraw corrections={[makeCorrection()]} />);

  await fireEvent.press(screen.getByTestId('withdraw-31'));

  expect(alertSpy.mock.calls[0]![0]).toBe('Withdraw this request?');
  await waitFor(() =>
    expect(mockRequest).toHaveBeenCalledWith(
      '/timekeeping/corrections/31/withdraw/',
      expect.objectContaining({ method: 'POST' }),
    ),
  );
});

it('does not withdraw when the confirmation is cancelled', async () => {
  alertSpy.mockImplementation((_t, _m, buttons) => buttons?.[0]?.onPress?.());
  await render(<SessionCorrections allowWithdraw corrections={[makeCorrection()]} />);
  await fireEvent.press(screen.getByTestId('withdraw-31'));
  expect(mockRequest).not.toHaveBeenCalled();
});

it('offers no withdraw for someone else’s request, a decided one, or when read-only', async () => {
  await render(
    <SessionCorrections
      allowWithdraw
      corrections={[
        makeCorrection({ id: 1, requested_by: { id: 999, name: 'Max Manager' } }),
        makeCorrection({ id: 2, status: 'approved' }),
      ]}
    />,
  );
  expect(screen.queryByTestId('withdraw-1')).toBeNull();
  expect(screen.queryByTestId('withdraw-2')).toBeNull();
});

it('hides withdraw on the read-only (staff) view', async () => {
  await render(<SessionCorrections corrections={[makeCorrection()]} />);
  expect(screen.queryByTestId('withdraw-31')).toBeNull();
});

it('disables withdrawing offline', async () => {
  mockOnline = false;
  await render(<SessionCorrections allowWithdraw corrections={[makeCorrection()]} />);
  expect(screen.getByTestId('withdraw-31')).toBeDisabled();
});

it('shows a withdraw failure in plain language', async () => {
  mockRequest.mockRejectedValue(new ApiError(409, 'correction_not_pending', 'x'));
  await render(<SessionCorrections allowWithdraw corrections={[makeCorrection()]} />);
  await fireEvent.press(screen.getByTestId('withdraw-31'));
  expect(await screen.findByTestId('withdraw-error')).toHaveTextContent(
    'This correction was already decided or withdrawn. Refresh to see it.',
  );
});
