import { Stack } from 'expo-router';

import { useAuth } from '@/features/auth/auth-provider';

/**
 * Route groups are gated by session and role. These guards are a UX concern only; the API enforces
 * authorisation on every request.
 *
 * Exactly one group is available at a time, and **the guards alone move the user**: when signing in
 * or out flips them, Expo Router leaves the now-protected group for the first available one. The
 * entry route (`index`) is protected too, except for a role this app version doesn't know.
 *
 * Earlier `index` was always available and redirected with `<Redirect>`. After signing in or out the
 * router fell back to `index`, whose redirect never ran, which left a blank screen until the app was
 * reloaded (reproduced in `root-navigator.test.tsx`).
 */
export function RootNavigator() {
  const { status, user } = useAuth();

  // Keep the screen blank while the stored session is restored.
  if (status === 'loading') return null;

  const role = user?.role;

  return (
    <Stack screenOptions={{ headerShown: false }}>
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

      {/* Only for a role this app version doesn't support: "Update required". */}
      <Stack.Protected guard={status === 'signedIn' && role === 'unknown'}>
        <Stack.Screen name="index" />
      </Stack.Protected>
    </Stack>
  );
}
