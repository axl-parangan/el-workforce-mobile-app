/**
 * Shared UI building blocks (React Native primitives only, no UI library),
 * styled with the EL WorkForce design tokens (src/theme/tokens.ts).
 */
import { Children, Fragment, isValidElement, type ReactNode } from 'react';
import {
  ActivityIndicator,
  Pressable,
  RefreshControl,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
  type TextInputProps,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { avatarColors, colors, palette, radii, shadows, spacing, typography } from '@/theme/tokens';

import { Icon } from './icon';

export { colors };

export function Screen({
  title,
  children,
  refreshing,
  onRefresh,
  topInset = false,
}: {
  title?: string;
  children: ReactNode;
  refreshing?: boolean;
  onRefresh?: () => void;
  /** Only for screens without a navigator header, which otherwise covers the top inset. */
  topInset?: boolean;
}) {
  return (
    <SafeAreaView
      style={styles.safe}
      edges={topInset ? ['top', 'left', 'right'] : ['left', 'right']}
    >
      <ScrollView
        contentContainerStyle={styles.content}
        keyboardShouldPersistTaps="handled"
        refreshControl={
          onRefresh ? (
            <RefreshControl
              refreshing={Boolean(refreshing)}
              onRefresh={onRefresh}
              tintColor={colors.primary}
            />
          ) : undefined
        }
      >
        {title ? <Text style={styles.title}>{title}</Text> : null}
        {children}
      </ScrollView>
    </SafeAreaView>
  );
}

/** White rounded content card. */
export function Card({ children, testID }: { children: ReactNode; testID?: string }) {
  return (
    <View testID={testID} style={styles.card}>
      {children}
    </View>
  );
}

/** A card of rows separated by hairlines (rows supply their own padding). */
export function ListCard({ children, testID }: { children: ReactNode; testID?: string }) {
  const items = Children.toArray(children).filter(isValidElement);
  if (items.length === 0) return null;
  return (
    <View testID={testID} style={styles.listCard}>
      {items.map((child, index) => (
        <Fragment key={child.key ?? index}>
          {index > 0 ? <View style={styles.separator} /> : null}
          {child}
        </Fragment>
      ))}
    </View>
  );
}

export function Heading({ children }: { children: ReactNode }) {
  return <Text style={styles.heading}>{children}</Text>;
}

/** Uppercase section label between cards, as in the design reference. */
export function SectionHeader({ children }: { children: ReactNode }) {
  return (
    <Text accessibilityRole="header" style={styles.sectionLabel}>
      {children}
    </Text>
  );
}

export function Body({
  children,
  muted,
  testID,
}: {
  children: ReactNode;
  muted?: boolean;
  testID?: string;
}) {
  return (
    <Text testID={testID} style={[styles.body, muted && styles.muted]}>
      {children}
    </Text>
  );
}

export function Button({
  label,
  onPress,
  variant = 'primary',
  disabled,
  busy,
  testID,
  compact,
}: {
  label: string;
  onPress: () => void;
  variant?: 'primary' | 'secondary' | 'danger';
  disabled?: boolean;
  busy?: boolean;
  testID?: string;
  /** Smaller, content-width button for list rows. */
  compact?: boolean;
}) {
  const inactive = disabled || busy;
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityState={{ disabled: Boolean(inactive), busy: Boolean(busy) }}
      testID={testID}
      disabled={Boolean(inactive)}
      onPress={inactive ? undefined : onPress}
      style={({ pressed }) => [
        styles.button,
        variant === 'primary' && [styles.buttonPrimary, !inactive && shadows.button],
        variant === 'secondary' && styles.buttonSecondary,
        variant === 'danger' && [styles.buttonDanger, !inactive && shadows.dangerButton],
        compact && styles.buttonCompact,
        inactive && styles.buttonDisabled,
        pressed && !inactive && styles.buttonPressed,
      ]}
    >
      {busy ? (
        <ActivityIndicator color={variant === 'secondary' ? colors.primary : colors.onPrimary} />
      ) : (
        <Text
          style={[
            styles.buttonText,
            compact && styles.buttonTextCompact,
            variant === 'secondary' && styles.buttonTextSecondary,
          ]}
        >
          {label}
        </Text>
      )}
    </Pressable>
  );
}

export function TextField({
  label,
  error,
  ...props
}: TextInputProps & { label: string; error?: string }) {
  return (
    <View style={styles.field}>
      <Text style={styles.label}>{label}</Text>
      <TextInput
        accessibilityLabel={label}
        placeholderTextColor={colors.faint}
        style={[styles.input, error ? styles.inputError : null]}
        {...props}
      />
      {error ? <Text style={styles.errorText}>{error}</Text> : null}
    </View>
  );
}

type Tone = 'info' | 'warning' | 'danger' | 'success';

const TONES: Record<Tone | 'neutral', { bg: string; fg: string }> = {
  info: { bg: colors.infoBg, fg: colors.primary },
  warning: { bg: colors.warningBg, fg: colors.warning },
  danger: { bg: colors.dangerBg, fg: colors.danger },
  success: { bg: colors.successBg, fg: colors.success },
  neutral: { bg: palette.tint, fg: colors.muted },
};

export function Banner({
  tone = 'info',
  children,
  testID,
}: {
  tone?: Tone;
  children: ReactNode;
  testID?: string;
}) {
  return (
    <View
      testID={testID}
      style={[styles.banner, { backgroundColor: TONES[tone].bg, borderLeftColor: TONES[tone].fg }]}
    >
      <Text style={styles.body}>{children}</Text>
    </View>
  );
}

/** Small rounded status pill (e.g. Assigned, Needs review, Coming soon). */
export function StatusBadge({
  label,
  tone = 'neutral',
  testID,
}: {
  label: string;
  tone?: Tone | 'neutral';
  testID?: string;
}) {
  return (
    <Text
      testID={testID}
      style={[styles.pill, { backgroundColor: TONES[tone].bg, color: TONES[tone].fg }]}
    >
      {label}
    </Text>
  );
}

/** Green when on, grey when off (on site / clocked in). */
export function StatusDot({ on, label }: { on: boolean; label: string }) {
  return (
    <View
      accessible
      accessibilityLabel={label}
      style={[styles.dot, { backgroundColor: on ? palette.greenDot : palette.offDot }]}
    />
  );
}

export function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  const letters = parts.length > 1 ? [parts[0]![0], parts[parts.length - 1]![0]] : [name[0]];
  return letters.join('').toUpperCase();
}

export function Avatar({ name }: { name: string }) {
  let hash = 0;
  for (const char of name) hash = (hash * 31 + char.charCodeAt(0)) >>> 0;
  return (
    <View style={[styles.avatar, { backgroundColor: avatarColors[hash % avatarColors.length] }]}>
      <Text style={styles.avatarText}>{initials(name)}</Text>
    </View>
  );
}

export function ListRow({
  title,
  subtitle,
  left,
  right,
  onPress,
  testID,
  chevron,
}: {
  title: string;
  subtitle?: string;
  left?: ReactNode;
  right?: ReactNode;
  onPress?: () => void;
  testID?: string;
  /** Show a chevron (defaults to true for pressable rows without a right element). */
  chevron?: boolean;
}) {
  const showChevron = chevron ?? (Boolean(onPress) && !right);
  const content = (
    <View style={styles.row}>
      {left}
      <View style={styles.rowText}>
        <Text style={styles.rowTitle} numberOfLines={2}>
          {title}
        </Text>
        {subtitle ? <Text style={styles.rowSub}>{subtitle}</Text> : null}
      </View>
      {right}
      {showChevron ? <Icon name="chevron-right" size={18} color={palette.chevron} /> : null}
    </View>
  );
  if (!onPress) return <View testID={testID}>{content}</View>;
  return (
    <Pressable
      testID={testID}
      accessibilityRole="button"
      onPress={onPress}
      style={({ pressed }) => pressed && styles.rowPressed}
    >
      {content}
    </Pressable>
  );
}

/** A label and value on one line inside a card (e.g. "Total hours logged  38.0 h"). */
export function KeyValue({
  label,
  value,
  testID,
}: {
  label: string;
  value: string;
  testID?: string;
}) {
  return (
    <View style={styles.keyValue}>
      <Text style={styles.muted}>{label}</Text>
      <Text testID={testID} style={styles.bigValue}>
        {value}
      </Text>
    </View>
  );
}

/** A statistic tile; ``value`` null renders an explicit "not available" dash. */
export function StatCard({
  value,
  label,
  testID,
}: {
  value: string | number | null;
  label: string;
  testID?: string;
}) {
  return (
    <View style={styles.stat} testID={testID}>
      <Text style={styles.statValue}>{value ?? '—'}</Text>
      <Text style={styles.statLabel}>{label}</Text>
    </View>
  );
}

export function StatRow({ children }: { children: ReactNode }) {
  return <View style={styles.statRow}>{children}</View>;
}

export function EmptyState({
  title,
  message,
  testID,
}: {
  title: string;
  message?: string;
  testID?: string;
}) {
  return (
    <View style={styles.empty} testID={testID}>
      <Text style={styles.emptyTitle}>{title}</Text>
      {message ? <Text style={styles.emptyText}>{message}</Text> : null}
    </View>
  );
}

export function Segmented<T extends string>({
  options,
  value,
  onChange,
}: {
  options: { value: T; label: string }[];
  value: T;
  onChange: (value: T) => void;
}) {
  return (
    <View style={styles.segmented}>
      {options.map((option) => {
        const selected = option.value === value;
        return (
          <Pressable
            key={option.value}
            accessibilityRole="button"
            accessibilityState={{ selected }}
            onPress={() => onChange(option.value)}
            style={[styles.segment, selected && styles.segmentActive]}
          >
            <Text style={selected ? styles.segmentTextActive : styles.segmentText}>
              {option.label}
            </Text>
          </Pressable>
        );
      })}
    </View>
  );
}

export function QueryState({
  isLoading,
  error,
  empty,
  emptyText = 'Nothing to show.',
}: {
  isLoading: boolean;
  error: string | null;
  empty?: boolean;
  emptyText?: string;
}) {
  if (isLoading) return <ActivityIndicator style={styles.spinner} color={colors.primary} />;
  if (error) return <Banner tone="danger">{error}</Banner>;
  if (empty) return <Body muted>{emptyText}</Body>;
  return null;
}

const cardBase = {
  backgroundColor: colors.card,
  borderRadius: radii.xl,
  borderWidth: 1,
  borderColor: colors.border,
  ...shadows.card,
};

const styles = StyleSheet.create({
  safe: { flex: 1, backgroundColor: colors.background },
  content: { padding: spacing.xl, paddingTop: 18, gap: spacing.md, paddingBottom: 44 },
  title: { ...typography.title, color: colors.text },
  heading: { ...typography.heading, color: colors.text },
  sectionLabel: { ...typography.label, color: colors.faint, marginTop: spacing.sm, marginLeft: 2 },
  body: { ...typography.body, color: colors.text },
  muted: { color: colors.muted, fontSize: 13.5 },
  card: { ...cardBase, padding: spacing.lg, gap: spacing.sm },
  listCard: { ...cardBase, overflow: 'hidden' },
  separator: { height: 1, backgroundColor: colors.border },
  button: {
    borderRadius: radii.lg,
    minHeight: 48,
    paddingHorizontal: 22,
    alignItems: 'center',
    justifyContent: 'center',
  },
  buttonPrimary: { backgroundColor: colors.primary },
  buttonSecondary: {
    backgroundColor: palette.tint,
    borderWidth: 1,
    borderColor: '#D3E1F8',
  },
  buttonDanger: { backgroundColor: colors.danger },
  buttonCompact: { minHeight: 36, paddingHorizontal: 14, borderRadius: 10 },
  buttonDisabled: { opacity: 0.45 },
  buttonPressed: { transform: [{ scale: 0.97 }] },
  buttonText: { color: colors.onPrimary, fontSize: 15, fontWeight: '700' },
  buttonTextCompact: { fontSize: 14 },
  buttonTextSecondary: { color: colors.primary },
  field: { gap: spacing.xs },
  label: { ...typography.small, color: colors.muted },
  input: {
    backgroundColor: colors.card,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: radii.md,
    paddingHorizontal: 14,
    paddingVertical: 12,
    fontSize: 16,
    color: colors.text,
  },
  inputError: { borderColor: colors.danger },
  errorText: { color: colors.danger, fontSize: 13 },
  banner: { borderRadius: radii.lg, padding: 14, borderLeftWidth: 4 },
  pill: {
    fontSize: 11.5,
    fontWeight: '700',
    paddingHorizontal: 10,
    paddingVertical: 4,
    borderRadius: radii.pill,
    overflow: 'hidden',
    letterSpacing: 0.2,
  },
  dot: { width: 9, height: 9, borderRadius: 5 },
  avatar: {
    width: 42,
    height: 42,
    borderRadius: 21,
    alignItems: 'center',
    justifyContent: 'center',
  },
  avatarText: { color: colors.onPrimary, fontSize: 14, fontWeight: '700' },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: spacing.md,
    paddingVertical: 13,
    paddingHorizontal: spacing.lg,
    minHeight: 56,
  },
  rowPressed: { backgroundColor: palette.tint },
  rowText: { flex: 1, gap: 1 },
  rowTitle: { ...typography.rowTitle, color: colors.text },
  rowSub: { ...typography.caption, color: colors.muted },
  keyValue: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: spacing.md,
  },
  bigValue: { ...typography.value, fontSize: 17, color: colors.text },
  statRow: { flexDirection: 'row', gap: 10 },
  stat: {
    ...cardBase,
    flex: 1,
    borderRadius: 16,
    padding: 14,
    alignItems: 'center',
  },
  statValue: { ...typography.stat, color: colors.text },
  statLabel: {
    fontSize: 11.5,
    fontWeight: '600',
    color: colors.muted,
    marginTop: 2,
    textAlign: 'center',
  },
  empty: {
    ...cardBase,
    padding: spacing.xxl,
    alignItems: 'center',
    gap: spacing.xs,
  },
  emptyTitle: { ...typography.heading, color: colors.text, textAlign: 'center' },
  emptyText: { ...typography.small, color: colors.muted, textAlign: 'center' },
  segmented: {
    flexDirection: 'row',
    borderRadius: radii.md,
    backgroundColor: '#DFE4EB',
    padding: 3,
    gap: 3,
  },
  segment: { flex: 1, paddingVertical: 8, alignItems: 'center', borderRadius: 10 },
  segmentActive: { backgroundColor: colors.card, ...shadows.card },
  segmentText: { fontSize: 14, color: colors.muted, fontWeight: '600' },
  segmentTextActive: { fontSize: 14, color: colors.primary, fontWeight: '700' },
  spinner: { marginVertical: spacing.xxl },
});
