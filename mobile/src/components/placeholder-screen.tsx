import { ScrollView, StyleSheet, View } from 'react-native';

import { colors, spacing } from '@/theme/tokens';

import { BrandHeader } from './app-header';
import { EmptyState } from './ui';

type Props = {
  title: string;
  description?: string;
};

/** A full-screen message on the brand header (e.g. an unsupported account role). */
export function PlaceholderScreen({ title, description }: Props) {
  return (
    <ScrollView style={styles.page} contentContainerStyle={styles.content}>
      <BrandHeader />
      <View style={styles.body}>
        <EmptyState title={title} message={description} />
      </View>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  page: { flex: 1, backgroundColor: colors.background },
  content: { paddingBottom: spacing.xxxl },
  body: { marginTop: -42, marginHorizontal: spacing.xl },
});
