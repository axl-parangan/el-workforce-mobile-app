import { formatTorontoTime } from './time-input';
import { KIND_LABELS, LUNCH_SHORT, type Correction } from './schemas';

/**
 * One line saying what a correction changes: "Clock-out time: Nov 24, 12:00 → Nov 24, 13:00" or
 * "Lunch: Unpaid → Paid" ("None → Paid" when the day had no recorded choice).
 */
export function describeChange(c: Correction): string {
  if (c.kind === 'lunch') {
    const was = c.original_lunch ? LUNCH_SHORT[c.original_lunch] : 'None';
    const now = c.requested_lunch ? LUNCH_SHORT[c.requested_lunch] : '?';
    return `${KIND_LABELS.lunch}: ${was} → ${now}`;
  }
  if (c.kind === 'client_manager') {
    const was = c.original_client_manager?.name ?? 'Not chosen';
    return `${KIND_LABELS.client_manager}: ${was} → ${c.requested_client_manager?.name ?? '?'}`;
  }
  const from = c.original_time ? `${formatTorontoTime(c.original_time)} → ` : '';
  return `${KIND_LABELS[c.kind]}: ${from}${c.requested_time ? formatTorontoTime(c.requested_time) : '?'}`;
}
