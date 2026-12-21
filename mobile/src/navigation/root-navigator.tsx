import { Stack } from 'expo-router';

import { useAuth } from '@/features/auth/auth-provider';

/**
 * Route groups are gated by session and role. These guards are a UX concern only; the API enforces
 * authorisation on every request.
 *
 * ``index`` is always available: it is where the router lands when the guards flip at sign-in or
 * sign-out, and it sends the user on (``app/index.tsx``). Protecting it instead works on some
 * Expo Router versions and shows "Unmatched Route" on others, so it stays unprotected.
 */
export function RootNavigator() {
  const { status, user } = useAuth();

  // Keep the screen blank while the stored session is restored.
  if (status === 'loading') return null;

  const role = user?.role;

  return (
    <Stack screenOptions={{ headerShown: false }}>
      <Stack.Screen name="index" />

      <Stack.Protected guard={status === 'signedOut'}>
        <Stack.Screen name="(auth)" />
      </Stack.Protected>

      <Stack.Protected guard={role === 'admin'}>
        <Stack.Screen name="(admin)" />
      </Stack.Protected>

      <Stack.Protected guard={role === 'manager'}>
        <Stack.Screen name="(manager)" />
      </Stack.Protected>

      <Stack.Protected guard={role === 'leadhand'}>
        <Stack.Screen name="(leadhand)" />
      </Stack.Protected>

      {/* "worker" is the stored value of the Employee role. */}
      <Stack.Protected guard={role === 'worker'}>
        <Stack.Screen name="(worker)" />
      </Stack.Protected>
    </Stack>
  );
}
