import { colors } from '@/theme/tokens';

import { AppHeader } from './app-header';

type HeaderProps = {
  navigation: { canGoBack: () => boolean; goBack: () => void };
  options: { title?: string };
  route: { name: string };
};

function header(subtitle?: string) {
  function StackHeader({ navigation, options, route }: HeaderProps) {
    return (
      <AppHeader
        title={options.title ?? route.name}
        subtitle={subtitle}
        onBack={navigation.canGoBack() ? () => navigation.goBack() : undefined}
      />
    );
  }
  return StackHeader;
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
