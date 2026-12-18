import { Modal, StyleSheet, View } from 'react-native';

import { Body, Button, Card, Heading } from '@/components/ui';
import type { ClientManagerOption } from '@/features/jobs/schemas';

/**
 * "Which Client Manager is this for?" (ADR 012, Phase 4 revised). Asked before a clock-in is
 * confirmed, never at clock-out. The names come from the cached job, so it works offline.
 * Nothing is preselected, even with a single name (D2); an answer is required (D1), and "Not
 * sure" is an explicit answer.
 */
export function ClientManagerQuestion({
  managers,
  prompt = 'Which Client Manager is this for?',
  busy = false,
  onAnswer,
  onCancel,
}: {
  managers: ClientManagerOption[];
  prompt?: string;
  busy?: boolean;
  /** A Client Manager id, or `null` for "Not sure". */
  onAnswer: (id: number | null) => void;
  onCancel: () => void;
}) {
  return (
    <Card testID="client-manager-question">
      <Heading>Client Manager</Heading>
      <Body>{prompt}</Body>
      {managers.map((manager) => (
        <Button
          key={manager.id}
          variant="secondary"
          testID={`client-manager-${manager.id}`}
          label={manager.name}
          disabled={busy}
          onPress={() => onAnswer(manager.id)}
        />
      ))}
      <Button
        variant="secondary"
        testID="client-manager-not-sure"
        label="Not sure"
        disabled={busy}
        onPress={() => onAnswer(null)}
      />
      <Button
        label="Cancel"
        variant="secondary"
        testID="client-manager-cancel"
        onPress={onCancel}
      />
    </Card>
  );
}

/** The question as a dialog over the current screen. */
export function ClientManagerDialog(
  props: Parameters<typeof ClientManagerQuestion>[0] & { visible: boolean },
) {
  const { visible, ...question } = props;
  return (
    <Modal visible={visible} transparent animationType="fade" onRequestClose={question.onCancel}>
      <View style={styles.backdrop}>
        <ClientManagerQuestion {...question} />
      </View>
    </Modal>
  );
}

const styles = StyleSheet.create({
  backdrop: {
    flex: 1,
    justifyContent: 'center',
    padding: 20,
    backgroundColor: 'rgba(15, 23, 42, 0.45)',
  },
});
