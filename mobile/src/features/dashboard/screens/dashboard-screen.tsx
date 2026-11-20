import { useRouter } from 'expo-router';
import { Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';

import { BrandHeader } from '@/components/app-header';
import { Icon, IconTile } from '@/components/icon';
import { StatusBadge } from '@/components/ui';
import { useAuth } from '@/features/auth/auth-provider';
import { useRolePath } from '@/features/auth/capabilities';
import { ROLE_LABELS } from '@/features/auth/schemas';
import { SyncStatus } from '@/features/timekeeping/components/sync-status';
import { colors, palette, radii, shadows, spacing, typography } from '@/theme/tokens';

import { dashboardItems, type DashboardItem } from '../menu';

/** Home: the brand header and a menu of the sections this account can use. */
export function DashboardScreen() {
  const { user } = useAuth();
  const router = useRouter();
  const to = useRolePath();
  const items = dashboardItems(user);
  const name = user?.employee?.name ?? user?.email ?? '';

  return (
    <ScrollView style={styles.page} contentContainerStyle={styles.content} bounces={false}>
      <BrandHeader />
      <View style={styles.menu} accessibilityRole="menu" testID="dashboard-menu">
        {items.map((item) => (
          <MenuItem key={item.key} item={item} onPress={() => router.push(to(item.path))} />
        ))}
      </View>
      <View style={styles.below}>
        <SyncStatus />
      </View>
      <Text style={styles.foot}>
        {name}
        {user ? ` · ${ROLE_LABELS[user.role]}` : ''}
      </Text>
    </ScrollView>
  );
}

export function MenuItem({ item, onPress }: { item: DashboardItem; onPress: () => void }) {
  return (
    <Pressable
      testID={`menu-${item.key}`}
      accessibilityRole="menuitem"
      accessibilityLabel={item.comingSoon ? `${item.label}, coming soon` : item.label}
      onPress={onPress}
      style={({ pressed }) => [styles.row, pressed && styles.rowPressed]}
    >
      <IconTile name={item.icon} />
      <Text style={styles.label}>{item.label}</Text>
      {item.comingSoon ? <StatusBadge label="Coming soon" /> : null}
      <Icon name="chevron-right" size={18} color={palette.chevron} />
    </Pressable>
  );
}

const styles = StyleSheet.create({
  page: { flex: 1, backgroundColor: colors.background },
  content: { paddingBottom: spacing.xxxl, flexGrow: 1 },
  menu: {
    marginTop: -42,
    marginHorizontal: spacing.xl,
    backgroundColor: colors.card,
    borderRadius: radii.xxl,
    padding: 10,
    ...shadows.menu,
  },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 15,
    minHeight: 68,
    paddingVertical: 10,
    paddingLeft: 10,
    paddingRight: spacing.md,
    borderRadius: 16,
  },
  rowPressed: { backgroundColor: palette.tint },
  label: { ...typography.menu, color: colors.text, flex: 1 },
  below: { marginHorizontal: spacing.xl, marginTop: spacing.lg, gap: spacing.md },
  foot: {
    marginTop: 'auto',
    paddingTop: spacing.xxl,
    textAlign: 'center',
    fontSize: 12,
    color: '#9AA7BD',
    fontWeight: '500',
    letterSpacing: 0.2,
  },
});
