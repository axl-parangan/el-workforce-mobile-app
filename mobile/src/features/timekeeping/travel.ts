/**
 * Travel time answered at every clock-out (approved 2026-12-09): how long the
 * travel to the site took. Paid at the normal rate, after the lunch deduction.
 * The server accepts 0–480 minutes in 5-minute steps; 0 means no travel.
 */
export const MAX_TRAVEL_MINUTES = 480;
export const TRAVEL_STEP_MINUTES = 5;

export const TRAVEL_PRESETS: { minutes: number; label: string }[] = [
  { minutes: 0, label: 'None' },
  { minutes: 15, label: '15 min' },
  { minutes: 30, label: '30 min' },
  { minutes: 45, label: '45 min' },
  { minutes: 60, label: '1 h' },
  { minutes: 90, label: '1 h 30' },
  { minutes: 120, label: '2 h' },
];

export function isValidTravel(minutes: number): boolean {
  return (
    Number.isInteger(minutes) &&
    minutes >= 0 &&
    minutes <= MAX_TRAVEL_MINUTES &&
    minutes % TRAVEL_STEP_MINUTES === 0
  );
}

/** Parses the "Other" field: whole minutes in 5-minute steps, or an error message. */
export function parseTravelMinutes(text: string): { minutes: number } | { error: string } {
  const value = text.trim();
  if (!/^\d+$/.test(value)) return { error: 'Enter the minutes as a whole number.' };
  const minutes = Number(value);
  if (minutes > MAX_TRAVEL_MINUTES) return { error: 'Travel can be at most 8 hours (480 min).' };
  if (minutes % TRAVEL_STEP_MINUTES !== 0) return { error: 'Use steps of 5 minutes.' };
  return { minutes };
}

/** "None", "45 min", "1 h", "1 h 30". */
export function formatTravel(minutes: number): string {
  if (minutes === 0) return 'None';
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  if (hours === 0) return `${rest} min`;
  return rest === 0 ? `${hours} h` : `${hours} h ${String(rest).padStart(2, '0')}`;
}
