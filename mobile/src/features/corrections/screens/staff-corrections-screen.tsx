import { useRouter } from 'expo-router';

import { describeError } from '@/api/error-messages';
import { Banner, Body, ListCard, ListRow, QueryState, Screen, StatusBadge } from '@/components/ui';
import { Capability, useCan, useRolePath } from '@/features/auth/capabilities';

import { useStaffCorrections } from '../hooks';
import { KIND_LABELS, STATUS_LABELS } from '../schemas';
import { formatAfter, formatTorontoTime } from '../time-input';

const TONES = {
  pending: 'warning',
  approved: 'success',
  rejected: 'danger',
  withdrawn: 'neutral',
} as const;

/** Managers and Admins: correction requests, pending first. */
export function StaffCorrectionsScreen() {
  const can = useCan();
  const router = useRouter();
  const to = useRolePath();
  const allowed = can(Capability.attendanceReview);
  const query = useStaffCorrections(allowed);
  const rows = query.data?.results ?? [];

  if (!allowed) {
    return (
      <Screen>
        <Banner tone="danger">Only Managers and Admins decide attendance corrections.</Banner>
      </Screen>
    );
  }
  return (
    <Screen refreshing={query.isRefetching} onRefresh={() => void query.refetch()}>
      <QueryState
        isLoading={query.isPending}
        error={query.error ? describeError(query.error) : null}
        empty={query.isSuccess && rows.length === 0}
        emptyText="No correction requests."
      />
      {rows.length ? (
        <ListCard testID="corrections-list">
          {rows.map((c) => {
            const after = formatAfter(c.requested_after_seconds);
            return (
              <ListRow
                key={c.id}
                testID={`correction-row-${c.id}`}
                title={`${c.session.employee.name} · ${c.session.job.job_number}`}
                subtitle={[
                  `${KIND_LABELS[c.kind]}: ${
                    c.original_time ? `${formatTorontoTime(c.original_time)} → ` : ''
                  }${formatTorontoTime(c.requested_time)}`,
                  after,
                ]
                  .filter(Boolean)
                  .join(' · ')}
                chevron
                onPress={() => router.push(to(`/attendance/corrections/${c.id}`))}
                right={<StatusBadge label={STATUS_LABELS[c.status]} tone={TONES[c.status]} />}
              />
            );
          })}
        </ListCard>
      ) : null}
      <Body muted>
        A pending request holds the employee&apos;s whole day back from payroll until you decide it.
      </Body>
    </Screen>
  );
}
