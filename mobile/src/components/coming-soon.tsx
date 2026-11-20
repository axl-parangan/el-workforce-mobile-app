import { StyleSheet, Text, View } from 'react-native';

import { colors, palette, radii, spacing } from '@/theme/tokens';

import { Body, Card, Heading, StatusBadge } from './ui';

/**
 * An honest placeholder for a feature without a backend yet: it shows the
 * intended structure but never invents figures and offers no actions.
 */
export function ComingSoonCard({
  title,
  message,
  testID,
}: {
  title: string;
  message: string;
  testID?: string;
}) {
  return (
    <Card testID={testID}>
      <View style={styles.titleRow}>
        <Heading>{title}</Heading>
        <StatusBadge label="Coming soon" />
      </View>
      <Body muted>{message}</Body>
    </Card>
  );
}

/** Label/value cells as in the reference; unavailable values show a dash. */
export function MetricGrid({ cells }: { cells: { label: string; value: string | null }[] }) {
  return (
    <View style={styles.grid}>
      {cells.map((cell) => (
        <View key={cell.label} style={styles.cell}>
          <Text style={styles.key}>{cell.label}</Text>
          <Text
            style={styles.value}
            accessibilityLabel={cell.value === null ? `${cell.label}: not available` : undefined}
          >
            {cell.value ?? '—'}
          </Text>
        </View>
      ))}
    </View>
  );
}

const styles = StyleSheet.create({
  titleRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: spacing.sm,
  },
  grid: { flexDirection: 'row', gap: 10, marginTop: spacing.xs },
  cell: { flex: 1, backgroundColor: palette.tint, borderRadius: radii.md, padding: spacing.md },
  key: {
    fontSize: 11.5,
    fontWeight: '600',
    color: colors.muted,
    letterSpacing: 0.4,
    textTransform: 'uppercase',
  },
  value: {
    fontSize: 19,
    fontWeight: '800',
    color: colors.text,
    marginTop: 3,
    fontVariant: ['tabular-nums'],
  },
});
