/**
 * Signing in and out moves the user to the right screen without a reload (the blank screen after
 * login or logout). The real root navigator runs under Expo Router's test renderer, with stand-ins
 * for each route group's screens.
 */
import { act, screen } from '@testing-library/react-native';
import { Stack } from 'expo-router';
import { renderRouter } from 'expo-router/testing-library';
import { Text } from 'react-native';

import Index from '../../app/index';
import { RootNavigator } from './root-navigator';

type Auth =
  | { status: 'loading'; user: null }
  | { status: 'signedOut'; user: null }
  | { status: 'signedIn'; user: { role: string } };

let mockAuth: Auth = { status: 'signedOut', user: null };
const mockListeners = new Set<() => void>();

jest.mock('@/features/auth/auth-provider', () => {
  const { useSyncExternalStore } = jest.requireActual<typeof import('react')>('react');
  return {
    useAuth: () =>
      useSyncExternalStore(
        (listener: () => void) => {
          mockListeners.add(listener);
          return () => mockListeners.delete(listener);
        },
        () => mockAuth,
      ),
  };
});

async function setAuth(next: Auth) {
  await act(async () => {
    mockAuth = next;
    mockListeners.forEach((listener) => listener());
  });
}

const signedIn = (role: string): Auth => ({ status: 'signedIn', user: { role } });
const plainStack = () => <Stack screenOptions={{ headerShown: false }} />;

function routes() {
  return {
    _layout: RootNavigator,
    index: Index,
    '(auth)/_layout': plainStack,
    '(auth)/sign-in': () => <Text>SIGN IN</Text>,
    ...Object.fromEntries(
      (['admin', 'manager', 'leadhand', 'worker'] as const).flatMap((role) => [
        [`(${role})/_layout`, plainStack],
        [`(${role})/${role}/index`, () => <Text>{`${role.toUpperCase()} HOME`}</Text>],
      ]),
    ),
  };
}

beforeEach(() => {
  mockAuth = { status: 'signedOut', user: null };
  mockListeners.clear();
});

it('opens the sign-in screen when signed out', async () => {
  await renderRouter(routes(), { initialUrl: '/' });
  expect(await screen.findByText('SIGN IN')).toBeTruthy();
});

it.each(['admin', 'manager', 'leadhand', 'worker'])(
  'signing in as %s goes to its home, and signing out comes back, without a reload',
  async (role) => {
    await renderRouter(routes(), { initialUrl: '/' });
    expect(await screen.findByText('SIGN IN')).toBeTruthy();

    await setAuth(signedIn(role));
    expect(await screen.findByText(`${role.toUpperCase()} HOME`)).toBeTruthy();
    expect(screen.queryByText('SIGN IN')).toBeNull();

    await setAuth({ status: 'signedOut', user: null });
    expect(await screen.findByText('SIGN IN')).toBeTruthy();
    expect(screen.queryByText(`${role.toUpperCase()} HOME`)).toBeNull();
  },
);

it('signs straight in to the home screen when a stored session is restored at launch', async () => {
  mockAuth = signedIn('manager');
  await renderRouter(routes(), { initialUrl: '/' });
  expect(await screen.findByText('MANAGER HOME')).toBeTruthy();
});

it('shows "Update required" for a role this app version does not know', async () => {
  await renderRouter(routes(), { initialUrl: '/' });
  await setAuth(signedIn('unknown'));
  expect(await screen.findByText('Update required')).toBeTruthy();
});

it('renders nothing while the stored session is being restored', async () => {
  mockAuth = { status: 'loading', user: null };
  await renderRouter(routes(), { initialUrl: '/' });
  expect(screen.queryByText('SIGN IN')).toBeNull();
  await setAuth({ status: 'signedOut', user: null });
  expect(await screen.findByText('SIGN IN')).toBeTruthy();
});
