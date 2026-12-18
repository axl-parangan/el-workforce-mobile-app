import { Body, Button, Card, Heading } from '@/components/ui';
import { hoursFromSeconds } from '../format';
import { SIGNOFF_STATE_LABELS, type SignOffGroup } from '../schemas';
import { reasonsLine } from './signoff-controls';

/**
 * The job groups holding payroll approval, each with its state and a shortcut to the group in the
 * By job view (ADR 014, S7). Shown from the run's own data, or from the refused approval's
 * `job_signoff_required` details, which are fresher.
 */
export function SignOffGateCard({
  groups,
  onGo,
}: {
  groups: SignOffGroup[];
  onGo: (group: SignOffGroup) => void;
}) {
  if (groups.length === 0) return null;
  return (
    <Card testID="signoff-gate">
      <Heading>Needs sign-off before approval</Heading>
      <Body muted>
        An Admin must sign off every job group of this period. {groups.length}{' '}
        {groups.length === 1 ? 'group is' : 'groups are'} not signed off.
      </Body>
      {groups.map((group) => {
        const id = `${group.job_id}-${group.client_manager?.id ?? 'none'}`;
        return (
          <Card key={id} testID={`gate-group-${id}`}>
            <Body>
              {group.client_name || 'No client'} · {group.job_number} ·{' '}
              {group.client_manager?.name ?? 'No Client Manager'}
            </Body>
            <Body muted>
              {SIGNOFF_STATE_LABELS[group.state]}
              {group.reasons.length ? ` (${reasonsLine(group.reasons)})` : ''} ·{' '}
              {group.session_count} {group.session_count === 1 ? 'session' : 'sessions'} ·{' '}
              {hoursFromSeconds(group.totals.payable_seconds)}
            </Body>
            <Button
              label="Go to group"
              variant="secondary"
              testID={`gate-go-${id}`}
              onPress={() => onGo(group)}
            />
          </Card>
        );
      })}
    </Card>
  );
}
