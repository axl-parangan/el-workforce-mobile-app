import { useState } from 'react';
import { Modal, StyleSheet, View } from 'react-native';

import { Body, Button, Card, Heading, TextField } from '@/components/ui';

import { parseTravelMinutes, TRAVEL_PRESETS } from '../travel';

/**
 * "How long did the travel to the site take?" Asked at every clock-out, before
 * any lunch question. Nothing is preselected: a preset answers at once, and
 * "Other" takes minutes in 5-minute steps.
 */
export function TravelQuestion({
  title = 'Travel time',
  prompt = 'How long did the travel to this site take?',
  busy = false,
  onAnswer,
  onCancel,
}: {
  title?: string;
  prompt?: string;
  busy?: boolean;
  onAnswer: (minutes: number) => void;
  onCancel: () => void;
}) {
  const [other, setOther] = useState<string | null>(null);
  const [error, setError] = useState<string | undefined>();

  function submitOther() {
    const parsed = parseTravelMinutes(other ?? '');
    if ('error' in parsed) {
      setError(parsed.error);
      return;
    }
    onAnswer(parsed.minutes);
  }

  return (
    <Card testID="travel-question">
      <Heading>{title}</Heading>
      <Body>{prompt}</Body>
      <View style={styles.row}>
        {TRAVEL_PRESETS.map((preset) => (
          <Button
            key={preset.minutes}
            compact
            variant="secondary"
            testID={`travel-${preset.minutes}`}
            label={preset.label}
            disabled={busy}
            onPress={() => onAnswer(preset.minutes)}
          />
        ))}
        <Button
          compact
          variant={other === null ? 'secondary' : 'primary'}
          testID="travel-other"
          label="Other"
          disabled={busy}
          onPress={() => setOther((current) => current ?? '')}
        />
      </View>
      {other !== null ? (
        <>
          <TextField
            label="Minutes (steps of 5)"
            testID="travel-other-minutes"
            value={other}
            onChangeText={(text) => {
              setOther(text);
              setError(undefined);
            }}
            keyboardType="number-pad"
            error={error}
          />
          <Button label="Use this time" testID="travel-other-confirm" onPress={submitOther} />
        </>
      ) : null}
      <Button label="Cancel" variant="secondary" testID="travel-cancel" onPress={onCancel} />
    </Card>
  );
}

/** The travel question as a dialog over the current screen. */
export function TravelDialog(props: Parameters<typeof TravelQuestion>[0] & { visible: boolean }) {
  const { visible, ...question } = props;
  return (
    <Modal visible={visible} transparent animationType="fade" onRequestClose={question.onCancel}>
      <View style={styles.backdrop}>
        <TravelQuestion {...question} />
      </View>
    </Modal>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  backdrop: {
    flex: 1,
    justifyContent: 'center',
    padding: 20,
    backgroundColor: 'rgba(15, 23, 42, 0.45)',
  },
});
