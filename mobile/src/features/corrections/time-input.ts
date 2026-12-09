import type { CorrectionKind } from './schemas';

/**
 * Correction times are entered and shown in the company timezone, America/Toronto
 * (ADR 008), whatever the phone's timezone, and sent as ISO 8601 with the correct
 * UTC offset for that date (it changes on daylight-saving dates).
 */
export const TORONTO = 'America/Toronto';
export const MIN_REASON_LENGTH = 10;

const wallClock = new Intl.DateTimeFormat('en-CA', {
  timeZone: TORONTO,
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hourCycle: 'h23',
});

function wallParts(instant: number) {
  const parts = Object.fromEntries(
    wallClock.formatToParts(new Date(instant)).map((p) => [p.type, p.value]),
  );
  return {
    year: Number(parts.year),
    month: Number(parts.month),
    day: Number(parts.day),
    hour: Number(parts.hour),
    minute: Number(parts.minute),
    second: Number(parts.second),
  };
}

/** Toronto's UTC offset at ``instant``, in minutes (-300 in winter, -240 in summer). */
export function torontoOffsetMinutes(instant: number): number {
  const p = wallParts(instant);
  const asUtc = Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute, p.second);
  return Math.round((asUtc - Math.floor(instant / 1000) * 1000) / 60000);
}

function pad(value: number): string {
  return String(value).padStart(2, '0');
}

function offsetText(minutes: number): string {
  const sign = minutes < 0 ? '-' : '+';
  const abs = Math.abs(minutes);
  return `${sign}${pad(Math.floor(abs / 60))}:${pad(abs % 60)}`;
}

export type TorontoResult = { iso: string } | { error: string };

/**
 * The ISO 8601 instant for a Toronto wall-clock ``date`` (YYYY-MM-DD), ``hour``
 * (0-23) and ``minute`` (0-59), with the right offset for that date.
 *
 * - A time that does not exist (clocks jump forward, 02:00-02:59 on the March
 *   change) is an error.
 * - A time that happens twice (clocks fall back, 01:00-01:59 on the November
 *   change) means the **first** one, still on daylight-saving time.
 */
export function torontoToIso(date: string, hour: number, minute: number): TorontoResult {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(date);
  if (!match || !Number.isInteger(hour) || !Number.isInteger(minute)) {
    return { error: 'Enter a valid time.' };
  }
  if (hour < 0 || hour > 23 || minute < 0 || minute > 59) {
    return { error: 'Hours are 0 to 23 and minutes 0 to 59.' };
  }
  const [year, month, day] = [Number(match[1]), Number(match[2]), Number(match[3])];
  const wanted = Date.UTC(year, month - 1, day, hour, minute);
  // The wall time is a valid instant if some offset maps back to it. Try the two
  // candidate offsets around the date and keep the matches (earliest first).
  const offsets = new Set([
    torontoOffsetMinutes(wanted - 24 * 3600000),
    torontoOffsetMinutes(wanted + 24 * 3600000),
  ]);
  const matches: number[] = [];
  for (const offset of offsets) {
    const instant = wanted - offset * 60000;
    if (torontoOffsetMinutes(instant) === offset) matches.push(instant);
  }
  if (matches.length === 0) {
    return { error: 'That time does not exist on this date because the clocks change.' };
  }
  const instant = Math.min(...matches);
  const offset = torontoOffsetMinutes(instant);
  return { iso: `${date}T${pad(hour)}:${pad(minute)}:00${offsetText(offset)}` };
}

/** The Toronto date (YYYY-MM-DD), hour and minute of an ISO instant. */
export function torontoParts(iso: string): { date: string; hour: number; minute: number } {
  const p = wallParts(Date.parse(iso));
  return { date: `${p.year}-${pad(p.month)}-${pad(p.day)}`, hour: p.hour, minute: p.minute };
}

/** "Nov 24, 16:00" in Toronto time (24-hour). */
export function formatTorontoTime(iso: string): string {
  const instant = new Date(iso);
  const date = new Intl.DateTimeFormat('en-CA', {
    timeZone: TORONTO,
    month: 'short',
    day: 'numeric',
  }).format(instant);
  const p = torontoParts(iso);
  return `${date}, ${pad(p.hour)}:${pad(p.minute)}`;
}

export function nextDay(date: string): string {
  const [year, month, day] = date.split('-').map(Number);
  return new Date(Date.UTC(year!, month! - 1, day! + 1)).toISOString().slice(0, 10);
}

/**
 * The dates a corrected time may be on. A clock-in stays on the session's work
 * date; a clock-out may be that day or the next (overnight work). The server
 * still decides (ADR 013).
 */
export function dateChoices(kind: CorrectionKind, workDate: string): string[] {
  return kind === 'clock_in' ? [workDate] : [workDate, nextDay(workDate)];
}

/** The kinds that make sense for a session in this state (the server re-checks). */
export function kindsFor(sessionStatus: 'open' | 'closed'): CorrectionKind[] {
  return sessionStatus === 'open' ? ['close_open_session', 'clock_in'] : ['clock_out', 'clock_in'];
}

export function reasonProblem(reason: string): string | null {
  const length = reason.trim().length;
  return length >= MIN_REASON_LENGTH
    ? null
    : `Give a reason of at least ${MIN_REASON_LENGTH} characters.`;
}

/** The live hint under the reason field: "4 of 10 characters" until it is long enough. */
export function reasonHint(reason: string): string {
  const length = reason.trim().length;
  return length >= MIN_REASON_LENGTH
    ? `${length} characters`
    : `${length} of ${MIN_REASON_LENGTH} characters (at least ${MIN_REASON_LENGTH - length} more)`;
}

/** "3 days after", "2 hours after": how late a request came (A2). */
export function formatAfter(seconds: number | null): string | null {
  if (seconds === null) return null;
  const s = Math.max(0, seconds);
  const plural = (n: number, unit: string) => `${n} ${unit}${n === 1 ? '' : 's'} after`;
  if (s < 60) return 'Moments after';
  if (s < 3600) return plural(Math.floor(s / 60), 'minute');
  if (s < 86400) return plural(Math.floor(s / 3600), 'hour');
  return plural(Math.floor(s / 86400), 'day');
}
