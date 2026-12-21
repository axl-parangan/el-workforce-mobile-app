import { Body, ListCard, ListRow, SectionHeader } from '@/components/ui';
import { formatDateTime } from '@/lib/company-time';

import { hoursAndMoney } from '../format';
import { EVENT_LABELS, type RunEvent } from '../schemas';

/** The run's append-only history, newest first (as the API sends it). */
export function RunHistory({ events }: { events: RunEvent[] }) {
  if (events.length === 0) return null;
  return (
    <>
      <SectionHeader>History</SectionHeader>
      <ListCard testID="payroll-history">
        {events.map((event) => (
          <ListRow
            key={event.id}
            title={`${EVENT_LABELS[event.action] ?? event.action} by ${event.user?.name || 'unknown'}`}
            subtitle={[
              formatDateTime(event.at),
              `${event.summary_totals.line_count} lines · ${hoursAndMoney(
                event.summary_totals.payable_hours,
                event.summary_totals.final_amount,
              )}`,
              event.reason ? `Reason: ${event.reason}` : null,
            ]
              .filter(Boolean)
              .join('\n')}
          />
        ))}
      </ListCard>
      <Body muted>History is kept permanently and cannot be edited.</Body>
    </>
  );
}
