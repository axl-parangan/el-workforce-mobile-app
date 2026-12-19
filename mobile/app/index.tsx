import { PlaceholderScreen } from '@/components/placeholder-screen';

/**
 * The entry route. The root guards send every signed-in or signed-out user straight to their own
 * route group (`src/navigation/root-navigator.tsx`), so this is reached only by an account whose role
 * this app version doesn't support.
 */
export default function Index() {
  return (
    <PlaceholderScreen
      title="Update required"
      description="This version of the app does not support your account role. Please update the app."
    />
  );
}
