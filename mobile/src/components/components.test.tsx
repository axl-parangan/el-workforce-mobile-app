import { fireEvent, render, screen } from '@testing-library/react-native';

import { SyncStatus } from '@/features/timekeeping/components/sync-status';

import { AppHeader } from './app-header';
import { screen as screenOptions, stackScreenOptions } from './navigation';
import { initials, ListCard, ListRow } from './ui';

let mockCounts = { unsynced: 0, recentlyRejected: 0, otherAccounts: 0 };
let mockOnline: boolean | undefined = true;
let mockCanGoBack = true;
const mockRequest = jest.fn();

jest.mock('@/offline/hooks', () => ({
  useOutboxCounts: () => ({ data: mockCounts, isSuccess: true }),
}));
jest.mock('@/offline/sync/sync-provider', () => ({
  useSync: () => ({ requestSync: mockRequest, syncing: false, lastReport: null }),
}));
jest.mock('expo-router', () => ({ useCanGoBack: () => mockCanGoBack }));
jest.mock('@/hooks/use-network-status', () => ({
  useNetworkStatus: () => ({ isOnline: mockOnline }),
}));

describe('AppHeader and stack options', () => {
  it('shows a back button only when there is somewhere to go back to', async () => {
    const onBack = jest.fn();
    await render(<AppHeader title="Time Log" subtitle="Track shifts" onBack={onBack} />);
    await fireEvent.press(screen.getByTestId('header-back'));
    expect(onBack).toHaveBeenCalled();
    expect(screen.getByText('Track shifts')).toBeTruthy();

    await render(<AppHeader title="Home" />);
    expect(screen.queryByTestId('header-back')).toBeNull();
  });

  it('builds headers from the navigator, honouring runtime titles', async () => {
    const Header = screenOptions('Jobs', 'Job sites').header;
    const goBack = jest.fn();
    mockCanGoBack = true;
    await render(
      <Header navigation={{ goBack }} options={{ title: 'J-12' }} route={{ name: '[id]/index' }} />,
    );
    expect(screen.getByText('J-12')).toBeTruthy();
    expect(screen.getByText('Job sites')).toBeTruthy();
    await fireEvent.press(screen.getByTestId('header-back'));
    expect(goBack).toHaveBeenCalled();
    expect(stackScreenOptions.animation).toBe('slide_from_right');
  });

  it('reads whether it can go back from the hook, never from navigation during render', async () => {
    const Header = screenOptions('Jobs').header;
    const navigation = {
      goBack: jest.fn(),
      canGoBack: jest.fn(() => {
        throw new Error('navigation.canGoBack() must not be called during render');
      }),
    };
    mockCanGoBack = false;
    const { rerender } = await render(
      <Header navigation={navigation} options={{ title: 'Jobs' }} route={{ name: 'index' }} />,
    );
    expect(screen.queryByTestId('header-back')).toBeNull();

    mockCanGoBack = true; // the stack changed (for example right after signing in)
    await rerender(
      <Header navigation={navigation} options={{ title: 'Jobs' }} route={{ name: 'index' }} />,
    );
    expect(screen.getByTestId('header-back')).toBeTruthy();
    expect(navigation.canGoBack).not.toHaveBeenCalled();
  });
});

describe('list primitives', () => {
  it('separates rows and skips empty children', async () => {
    await render(
      <ListCard testID="list">
        <ListRow title="One" />
        {null}
        <ListRow title="Two" />
      </ListCard>,
    );
    expect(screen.getByText('One')).toBeTruthy();
    expect(screen.getByText('Two')).toBeTruthy();
  });

  it('derives avatar initials', () => {
    expect(initials('Ana Maria Crew')).toBe('AC');
    expect(initials('wendy')).toBe('W');
  });
});

describe('SyncStatus (pending punch indicators)', () => {
  it('shows waiting, other-account and refused punches', async () => {
    mockCounts = { unsynced: 2, recentlyRejected: 1, otherAccounts: 3 };
    mockOnline = false;
    await render(<SyncStatus />);

    expect(screen.getByTestId('sync-pending')).toHaveTextContent(
      '2 punches saved on this phone will be sent automatically when you are back online.',
    );
    expect(screen.getByTestId('sync-other-accounts')).toHaveTextContent(/waiting for that account/);
    expect(screen.getByTestId('sync-rejected')).toHaveTextContent(/1 punch refused/);
    await fireEvent.press(screen.getByTestId('sync-now'));
    expect(mockRequest).toHaveBeenCalled();
  });

  it('confirms when everything has been sent', async () => {
    mockCounts = { unsynced: 0, recentlyRejected: 0, otherAccounts: 0 };
    await render(<SyncStatus showWhenClear />);
    expect(screen.getByTestId('sync-clear')).toBeTruthy();
    expect(screen.queryByTestId('sync-pending')).toBeNull();
  });
});
