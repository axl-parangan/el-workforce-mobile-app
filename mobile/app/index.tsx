import { useRouter } from 'expo-router';
import { useEffect } from 'react';

import { PlaceholderScreen } from '@/components/placeholder-screen';
import { useAuth } from '@/features/auth/auth-provider';

const HOME = {
  admin: '/admin',
  manager: '/manager',
  leadhand: '/leadhand',
  worker: '/worker',
} as const;

/**
 * Entry point: sends the user to the route group that matches their session and role, and again
 * whenever that changes (signing in or out leaves the router on this screen).
 *
 * An effect on the destination, not ``<Redirect>``: a ``Redirect`` that is already mounted is not
 * run again when the destination changes, which left a blank screen after signing in or out on
 * Expo Router 58.1 (the test in ``src/navigation`` runs this on every installed version).
 */
export default function Index() {
  const { status, user } = useAuth();
  const router = useRouter();
  const target =
    status !== 'signedIn' ? '/sign-in' : user.role === 'unknown' ? null : HOME[user.role];

  useEffect(() => {
    if (target) router.replace(target);
  }, [router, target]);

  return target ? null : (
    <PlaceholderScreen
      title="Update required"
      description="This version of the app does not support your account role. Please update the app."
    />
  );
}
