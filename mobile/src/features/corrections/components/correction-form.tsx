import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useRouter } from 'expo-router';
import { useState } from 'react';
import { StyleSheet, View } from 'react-native';

import { describeError } from '@/api/error-messages';
import { Banner, Body, Button, Card, Heading, Segmented, TextField } from '@/components/ui';
import { TravelQuestion } from '@/features/timekeeping/components/travel-question';
import { formatTravel } from '@/features/timekeeping/travel';
import { useNetworkStatus } from '@/hooks/use-network-status';
import { confirmAction } from '@/lib/confirm';

import { directCorrection, requestCorrection } from '../api';
import { correctionKeys } from '../hooks';
import { KIND_LABELS, type CorrectionKind } from '../schemas';
import {
  dateChoices,
  formatTorontoTime,
  kindsFor,
  reasonHint,
  reasonProblem,
  torontoParts,
  torontoToIso,
} from '../time-input';

/** What the form needs to know about the session being corrected (effective times). */
export type CorrectionTarget = {
  id: number;
  label: string;
  workDate: string;
  status: 'open' | 'closed';
  clockIn: string | null;
  clockOut: string | null;
  /** The session's current travel answer (effective), or null when not answered. */
  travelMinutes?: number | null;
};

/** A clock-out correction opens on the current clock-out, so only the travel can change. */
function prefill(kind: CorrectionKind, target: CorrectionTarget) {
  if (kind !== 'clock_out' || !target.clockOut) return null;
  const parts = torontoParts(target.clockOut);
  const choices = dateChoices(kind, target.workDate);
  return {
    date: choices.includes(parts.date) ? parts.date : choices[0]!,
    hour: String(parts.hour),
    minute: String(parts.minute).padStart(2, '0'),
  };
}

/** Online only; an employee's request, or a Manager's or Admin's direct correction. */
export function CorrectionForm({
  target,
  mode,
}: {
  target: CorrectionTarget;
  mode: 'request' | 'direct';
}) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const { isOnline } = useNetworkStatus();
  const offline = isOnline === false;
  const kinds = kindsFor(target.status);
  const [kind, setKind] = useState<CorrectionKind>(kinds[0]!);
  const dates = dateChoices(kind, target.workDate);
  const start = prefill(kind, target);
  const [date, setDate] = useState(start?.date ?? dates[0]!);
  const [hour, setHour] = useState(start?.hour ?? '');
  const [minute, setMinute] = useState(start?.minute ?? '');
  const [reason, setReason] = useState('');
  const [travel, setTravel] = useState<number | null>(null);
  const [askTravel, setAskTravel] = useState(false);
  const [touched, setTouched] = useState(false);

  const closing = kind === 'close_open_session';
  // Travel is asked for a clock-out time (optional: leave it) and when closing (required).
  const asksTravel = closing || kind === 'clock_out';
  const chosenDate = dates.includes(date) ? date : dates[0]!;
  const hourNumber = /^\d{1,2}$/.test(hour.trim()) ? Number(hour) : NaN;
  const minuteNumber = /^\d{1,2}$/.test(minute.trim()) ? Number(minute) : NaN;
  const time = torontoToIso(chosenDate, hourNumber, minuteNumber);
  const timeError = 'error' in time ? time.error : null;
  const problem = reasonProblem(reason);
  const original =
    kind === 'clock_in' ? target.clockIn : kind === 'clock_out' ? target.clockOut : null;
  const currentTravel = target.travelMinutes ?? null;
  // The server refuses a clock-out correction that changes neither the time nor the travel.
  const nothingChanged =
    kind === 'clock_out' &&
    original !== null &&
    'iso' in time &&
    Date.parse(time.iso) === Date.parse(original) &&
    (travel === null || travel === currentTravel);

  const submit = useMutation({
    mutationFn: () => {
      if ('error' in time) throw new Error(time.error);
      const input = {
        kind,
        requested_time: time.iso,
        reason: reason.trim(),
        ...(asksTravel && travel !== null ? { travel_minutes: travel } : {}),
      };
      return mode === 'direct'
        ? directCorrection(target.id, input)
        : requestCorrection(target.id, input);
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
    if (timeError || problem || (closing && travel === null) || nothingChanged) return;
    if (mode === 'direct') {
      const ok = await confirmAction(
        'Apply this correction now?',
        `${KIND_LABELS[kind]} for ${target.label}: ${formatTorontoTime(
          'iso' in time ? time.iso : '',
        )}.\nIt takes effect immediately and is recorded under your name.`,
        'Apply',
      );
      if (!ok) return;
    }
    submit.mutate();
  }

  return (
    <>
      <Card testID="correction-session">
        <Heading>{target.label}</Heading>
        <Body muted>Work date {target.workDate} · times are in Toronto (company) time.</Body>
      </Card>
      {offline ? (
        <Banner tone="warning" testID="corrections-offline">
          Corrections need an internet connection.
        </Banner>
      ) : null}
      {submit.error ? (
        <Banner tone="danger" testID="correction-error">
          {describeError(submit.error)}
        </Banner>
      ) : null}

      <Card>
        <Heading>What needs correcting?</Heading>
        <Segmented
          value={kind}
          onChange={(next) => {
            const next_ = prefill(next, target);
            setKind(next);
            setDate(next_?.date ?? dateChoices(next, target.workDate)[0]!);
            setHour(next_?.hour ?? '');
            setMinute(next_?.minute ?? '');
            setTravel(null);
            setAskTravel(false);
          }}
          options={kinds.map((k) => ({ value: k, label: KIND_LABELS[k] }))}
        />
        <Body testID="correction-original">
          {closing
            ? `The session has been open since ${target.clockIn ? formatTorontoTime(target.clockIn) : 'an unknown time'}.`
            : original
              ? `Currently: ${formatTorontoTime(original)}`
              : 'Currently: not recorded'}
        </Body>
      </Card>

      <Card>
        <Heading>{closing ? 'When did you finish?' : 'The correct time'}</Heading>
        {dates.length === 1 ? (
          <Body testID="correction-date-fixed">
            Date: {dates[0]} (the session&apos;s work date)
          </Body>
        ) : (
          <Segmented
            value={chosenDate}
            onChange={setDate}
            options={dates.map((d, i) => ({
              value: d,
              label: i === 0 ? `${d} (work date)` : `${d} (next day)`,
            }))}
          />
        )}
        <View style={styles.row}>
          <View style={styles.grow}>
            <TextField
              label="Hour (0–23)"
              testID="correction-hour"
              value={hour}
              onChangeText={setHour}
              keyboardType="number-pad"
              maxLength={2}
            />
          </View>
          <View style={styles.grow}>
            <TextField
              label="Minute (0–59)"
              testID="correction-minute"
              value={minute}
              onChangeText={setMinute}
              keyboardType="number-pad"
              maxLength={2}
            />
          </View>
        </View>
        {touched && timeError ? <Banner tone="danger">{timeError}</Banner> : null}
        {!timeError && 'iso' in time ? (
          <Body muted testID="correction-preview">
            Will be recorded as {formatTorontoTime(time.iso)} (Toronto).
          </Body>
        ) : null}
      </Card>

      {asksTravel ? (
        <Card>
          <Heading>Travel time</Heading>
          {!closing ? (
            <Body muted testID="correction-travel-current">
              Currently: {currentTravel === null ? 'not answered' : formatTravel(currentTravel)}.
              Leave it if it was right, or choose a new answer.
            </Body>
          ) : null}
          {askTravel ? (
            <TravelQuestion
              title="Travel time"
              prompt="How long did the travel to the site take?"
              onAnswer={(minutes) => {
                setTravel(minutes);
                setAskTravel(false);
              }}
              onCancel={() => setAskTravel(false)}
            />
          ) : (
            <>
              <Body testID="correction-travel">
                {travel === null
                  ? closing
                    ? 'Not answered yet. Choose how long the travel took (None if there was none).'
                    : 'Not changing the travel time.'
                  : `Travel: ${formatTravel(travel)}`}
              </Body>
              <Button
                compact
                variant="secondary"
                label={travel === null ? 'Choose travel time' : 'Change travel time'}
                testID="correction-travel-choose"
                onPress={() => setAskTravel(true)}
              />
              {touched && closing && travel === null ? (
                <Banner tone="danger">Answer the travel question first.</Banner>
              ) : null}
            </>
          )}
        </Card>
      ) : null}
      {touched && nothingChanged ? (
        <Banner tone="danger" testID="correction-nothing-changed">
          Nothing has changed. Choose a different time or a different travel time.
        </Banner>
      ) : null}

      <Card>
        <Heading>Reason</Heading>
        <TextField
          label="Why does it need correcting?"
          testID="correction-reason"
          value={reason}
          onChangeText={setReason}
          multiline
          placeholder="For example: forgot to clock out at the site"
        />
        <Body muted={!problem} testID="reason-hint">
          {reasonHint(reason)}
        </Body>
        {touched && problem ? <Banner tone="danger">{problem}</Banner> : null}
      </Card>

      <Button
        label={mode === 'direct' ? 'Apply correction' : 'Send request'}
        testID="correction-submit"
        busy={submit.isPending}
        disabled={offline || askTravel}
        onPress={() => void send()}
      />
      <Body muted>
        {mode === 'direct'
          ? 'The correction takes effect at once and cannot be undone here.'
          : 'A Manager or Admin decides your request. Until then your day is not paid.'}
      </Body>
    </>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row', gap: 12 },
  grow: { flex: 1 },
});
