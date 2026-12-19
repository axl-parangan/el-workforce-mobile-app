import { useCanGoBack } from 'expo-router';

import { colors } from '@/theme/tokens';

import { AppHeader } from './app-header';

type HeaderProps = {
  navigation: { goBack: () => void };
  options: { title?: string };
  route: { name: string };
};

/**
 * ``useCanGoBack`` re-renders when the stack changes. Calling ``navigation.canGoBack()`` while
 * rendering returns a stale value (and warns), which showed up right after signing in or out, when
 * the stacks are rebuilt.
 */
function StackHeader({
  navigation,
  options,
  route,
  subtitle,
}: HeaderProps & { subtitle?: string }) {
  const canGoBack = useCanGoBack();
  return (
    <AppHeader
      title={options.title ?? route.name}
      subtitle={subtitle}
      onBack={canGoBack ? () => navigation.goBack() : undefined}
    />
  );
}

function header(subtitle?: string) {
  // A real component (rendered as an element), so the hook above runs in its own render.
  return function Header(props: HeaderProps) {
    return <StackHeader {...props} subtitle={subtitle} />;
  };
}

/** Stack defaults: the EL WorkForce gradient header and native slide transitions. */
export const stackScreenOptions = {
  animation: 'slide_from_right',
  contentStyle: { backgroundColor: colors.background },
  header: header(),
} as const;

/**
 * Options for one stack screen: its title and an optional subtitle, as in the
 * design reference. A screen may still change its title at runtime with
 * `<Stack.Screen options={{ title }} />`.
 */
export function screen(title: string, subtitle?: string) {
  return { title, header: header(subtitle) };
}
