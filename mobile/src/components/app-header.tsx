import type { ReactNode } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { colors, gradients, palette, spacing, typography } from '@/theme/tokens';

import { Icon } from './icon';

/** "EL / WORKFORCE" lockup on the brand gradient (dashboard, sign-in). */
export function BrandHeader({ children }: { children?: ReactNode }) {
  const insets = useSafeAreaInsets();
  return (
    <View style={[styles.brand, gradients.header, { paddingTop: insets.top + 56 }]}>
      <View accessible accessibilityRole="header" accessibilityLabel="EL WorkForce">
        <Text style={styles.el}>EL</Text>
        <Text style={styles.wf}>WORKFORCE</Text>
      </View>
      {children}
    </View>
  );
}

/** Gradient detail header: back button, title and optional subtitle. */
export function AppHeader({
  title,
  subtitle,
  onBack,
}: {
  title: string;
  subtitle?: string;
  onBack?: () => void;
}) {
  const insets = useSafeAreaInsets();
  return (
    <View style={[styles.header, gradients.header, { paddingTop: insets.top + spacing.md }]}>
      <View style={styles.nav}>
        {onBack ? (
          <Pressable
            accessibilityRole="button"
            accessibilityLabel="Back"
            testID="header-back"
            onPress={onBack}
            hitSlop={8}
            style={({ pressed }) => [styles.back, pressed && styles.backPressed]}
          >
            <Icon name="chevron-left" size={24} />
          </Pressable>
        ) : null}
        <Text style={styles.title} numberOfLines={1} accessibilityRole="header">
          {title}
        </Text>
      </View>
      {subtitle ? <Text style={styles.subtitle}>{subtitle}</Text> : null}
    </View>
  );
}

const styles = StyleSheet.create({
  brand: { alignItems: 'center', paddingBottom: 78, paddingHorizontal: 26 },
  el: { ...typography.brand, color: colors.onPrimary, textAlign: 'center' },
  wf: {
    ...typography.brandSub,
    color: colors.onPrimary,
    textAlign: 'center',
    marginTop: 10,
    marginRight: -7,
  },
  header: { paddingHorizontal: 18, paddingBottom: spacing.xl },
  nav: { flexDirection: 'row', alignItems: 'center', gap: 6, minHeight: 40 },
  back: {
    width: 40,
    height: 40,
    marginLeft: -8,
    borderRadius: 20,
    alignItems: 'center',
    justifyContent: 'center',
  },
  backPressed: { backgroundColor: 'rgba(255,255,255,0.16)' },
  title: { ...typography.title, color: colors.onPrimary, flex: 1 },
  subtitle: {
    marginTop: spacing.sm,
    marginLeft: 4,
    fontSize: 13.5,
    color: palette.whiteSoft,
    fontWeight: '500',
  },
});
