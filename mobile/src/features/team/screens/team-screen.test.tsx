import { fireEvent, screen, waitFor } from '@testing-library/react-native';

import type { CurrentUser } from '@/features/auth/schemas';
import type { Crew } from '@/features/timekeeping/schemas';
import { makeJob, makeUser } from '@/test-utils/fixtures';
import { renderWithQuery as render } from '@/test-utils/render';

import { TeamScreen } from './team-screen';

let mockUser: CurrentUser;
const mockPush = jest.fn();
const mockSearch = jest.fn();
const mockStaff = jest.fn();
const mockCrewFor = jest.fn();

jest.mock('@/features/auth/auth-provider', () => ({ useAuth: () => ({ user: mockUser }) }));
jest.mock('expo-router', () => ({ useRouter: () => ({ push: mockPush }) }));
jest.mock('@/features/jobs/api', () => ({
  searchEmployees: (...args: unknown[]) => mockSearch(...args),
}));
jest.mock('@/features/timekeeping/api', () => ({
  listStaffSessions: (...args: unknown[]) => mockStaff(...args),
}));
const mockManaged = makeJob({ id: 1, name: 'Warehouse' }, { manages_job: true });
const mockJoinedOnly = makeJob({ id: 2, name: 'Tower' }, { manages_job: false });
jest.mock('@/features/jobs/hooks', () => ({
  useAssignedJobs: () => ({
    data: {
      data: [mockManaged, mockJoinedOnly],
      fetchedAt: new Date().toISOString(),
      fromCache: false,
    },
    isPending: false,
    isSuccess: true,
    refetch: jest.fn(),
  }),
}));
jest.mock('@/features/timekeeping/hooks', () => ({
  useCrew: (jobId: number) => mockCrewFor(jobId),
}));

const employees = [
  {
    id: 30,
    name: 'Ana Crew',
    employee_number: 'E-30',
    is_active: true,
    has_account: true,
    account: { role: 'worker', is_active: true },
  },
  {
    id: 40,
    name: 'Field Hand',
    employee_number: null,
    is_active: true,
    has_account: false,
    account: null,
  },
];

beforeEach(() => {
  jest.clearAllMocks();
  mockSearch.mockResolvedValue({ count: 2, next: null, previous: null, results: employees });
  mockStaff.mockResolvedValue({
    count: 1,
    next: null,
    previous: null,
    results: [
      { employee: { id: 30, name: 'Ana Crew' }, job: { id: 1, job_number: 'J-1', name: 'W' } },
    ],
  });
});

it('gives Managers the directory with real on-site status', async () => {
  mockUser = makeUser('manager');
  await render(<TeamScreen />);

  await waitFor(() => expect(screen.getByTestId('team-on-site')).toHaveTextContent('1 of 2'));
  expect(screen.getByTestId('team-employee-30')).toHaveTextContent(/On site · J-1/);
  expect(screen.getByLabelText('On site')).toBeTruthy();
  expect(screen.getByTestId('team-employee-40')).toHaveTextContent(/No app account/);
  expect(mockStaff).toHaveBeenCalledWith('all', { session_status: 'open', page_size: 100 });
  expect(mockCrewFor).not.toHaveBeenCalled();
  expect(screen.getByTestId('team-directory')).not.toHaveTextContent(/rate|\$/);
});

it('gives LeadHands only the crews of jobs they manage, never the directory', async () => {
  mockUser = makeUser('leadhand');
  const crew: Crew = {
    job: { id: 1, job_number: 'J-1' },
    crew: [
      {
        employee: { id: 30, name: 'Ana Crew', has_account: true },
        assignment_id: 1,
        clocked_in: true,
        open_session: {
          id: 9,
          job: { id: 1, job_number: 'J-1', name: 'W' },
          clock_in_at: '2026-03-10T08:00:00-04:00',
        },
      },
    ],
  };
  mockCrewFor.mockReturnValue({
    data: { data: crew, fetchedAt: new Date().toISOString(), fromCache: false },
    isPending: false,
  });
  await render(<TeamScreen />);

  expect(mockCrewFor.mock.calls.map(([id]) => id)).toEqual(expect.arrayContaining([1]));
  expect(mockCrewFor.mock.calls.map(([id]) => id)).not.toContain(2);
  expect(screen.getByTestId('team-crew-1')).toHaveTextContent(/Clocked in here since 08:00/);
  expect(screen.queryByTestId('team-crew-2')).toBeNull();
  expect(mockSearch).not.toHaveBeenCalled();
  expect(mockStaff).not.toHaveBeenCalled();

  await fireEvent.press(screen.getByTestId('team-open-crew-1'));
  expect(mockPush).toHaveBeenCalledWith('/leadhand/jobs/1/crew');
});

it('refuses Employees without calling any staff endpoint', async () => {
  mockUser = makeUser('worker');
  await render(<TeamScreen />);

  expect(screen.getByText('You do not have access to the team directory.')).toBeTruthy();
  expect(mockSearch).not.toHaveBeenCalled();
  expect(mockStaff).not.toHaveBeenCalled();
  expect(mockCrewFor).not.toHaveBeenCalled();
});
