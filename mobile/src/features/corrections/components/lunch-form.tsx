import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useRouter } from 'expo-router';
import { useState } from 'react';

import { describeError } from '@/api/error-messages';
import { Banner, Body, Button, Card, Heading, TextField } from '@/components/ui';
import { LUNCH_LABELS } from '@/features/timekeeping/punch-events';
import { useNetworkStatus } from '@/hooks/use-network-status';
import { confirmAction } from '@/lib/confirm';

import { directCorrection, requestDayLunch } from '../api';
import { correctionKeys } from '../hooks';
import { LUNCH_SHORT, type LunchChoice } from '../schemas';
import { reasonHint, reasonProblem } from '../time-input';

/** What the form needs to know about the day whose lunch is being changed. */
export type LunchTarget = {
  /** Any session of the day: the server attaches the correction to the day's own session. */
  sessionId: number;
  workDate: string;
  label: string;
  /** The effective lunch now, or null when the day has no lunch. */
  effective: LunchChoice | null;
  /** What the finishing clock-out recorded, or null when the day was never finished. */
  recorded: LunchChoice | null;
};

export const NO_LUNCH_TEXT = 'No lunch recorded (the day was not finished)';

/** Online only; an employee's request for their own day, or a Manager's or Admin's direct change. */
export function LunchForm({ target, mode }: { target: LunchTarget; mode: 'request' | 'direct' }) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const { isOnline } = useNetworkStatus();
  const offline = isOnline === false;
  const [choice, setChoice] = useState<LunchChoice | null>(null);
  const [reason, setReason] = useState('');
  const [touched, setTouched] = useState(false);

  const problem = reasonProblem(reason);
  const unchanged = choice !== null && choice === target.effective;

  const submit = useMutation({
    mutationFn: () => {
      if (choice === null) throw new Error('Choose paid or unpaid lunch.');
      return mode === 'direct'
        ? directCorrection(target.sessionId, {
            kind: 'lunch',
            requested_lunch: choice,
            reason: reason.trim(),
          })
        : requestDayLunch(target.workDate, { requested_lunch: choice, reason: reason.trim() });
    },
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['timekeeping'] }),
        queryClient.invalidateQueries({ queryKey: correctionKeys.all }),
        queryClient.invalidateQueries({ queryKey: ['payroll'] }),
      ]);
      router.back();
    },
  });

  async function send() {
    setTouched(true);
    if (choice === null || unchanged || problem) return;
    if (mode === 'direct') {
      const ok = await confirmAction(
        'Change this lunch now?',
        `Lunch for ${target.label} on ${target.workDate}: ${LUNCH_LABELS[choice]}.\nIt takes effect immediately and is recorded under your name.`,
        'Apply',
      );
      if (!ok) return;
    }
    submit.mutate();
  }

  return (
    <>
      <Card testID="lunch-session">
        <Heading>{target.label}</Heading>
        <Body muted>Work date {target.workDate}. Lunch is decided for the whole day.</Body>
      </Card>
      {offline ? (
        <Banner tone="warning" testID="corrections-offline">
          Corrections need an internet connection.
        </Banner>
      ) : null}
      {submit.error ? (
        <Banner tone="danger" testID="lunch-error">
          {describeError(submit.error)}
        </Banner>
      ) : null}

      <Card>
        <Heading>Lunch for this day</Heading>
        <Body testID="lunch-current">
          {target.effective === null
            ? NO_LUNCH_TEXT
            : `Currently: ${LUNCH_LABELS[target.effective]}${
                target.recorded && target.recorded !== target.effective
                  ? ` (recorded as ${LUNCH_SHORT[target.recorded].toLowerCase()})`
                  : ''
              }`}
        </Body>
        {(['paid', 'unpaid'] as const).map((value) => (
          <Button
            key={value}
            variant={choice === value ? 'primary' : 'secondary'}
            label={LUNCH_LABELS[value]}
            testID={`lunch-${value}`}
            onPress={() => setChoice(value)}
          />
        ))}
        {choice !== null ? (
          <Body muted testID="lunch-selected">
            Selected: {LUNCH_LABELS[choice]}
          </Body>
        ) : null}
        {touched && choice === null ? (
          <Banner tone="danger" testID="lunch-choice-error">
            Choose paid or unpaid lunch.
          </Banner>
        ) : null}
        {touched && unchanged ? (
          <Banner tone="danger" testID="lunch-unchanged">
            That is already the lunch for this day. Choose the other one.
          </Banner>
        ) : null}
      </Card>

      <Card>
        <Heading>Reason</Heading>
        <TextField
          label="Why does it need changing?"
          testID="lunch-reason"
          value={reason}
          onChangeText={setReason}
          multiline
          placeholder="For example: I tapped the wrong choice"
        />
        <Body muted={!problem} testID="reason-hint">
          {reasonHint(reason)}
        </Body>
        {touched && problem ? <Banner tone="danger">{problem}</Banner> : null}
      </Card>

      <Button
        label={mode === 'direct' ? 'Apply lunch change' : 'Send request'}
        testID="lunch-submit"
        busy={submit.isPending}
        disabled={offline}
        onPress={() => void send()}
      />
      <Body muted>
        {mode === 'direct'
          ? 'The change takes effect at once. Pay for the day is recalculated.'
          : 'A Manager or Admin decides your request. Until then your day is not paid.'}
      </Body>
    </>
  );
}
