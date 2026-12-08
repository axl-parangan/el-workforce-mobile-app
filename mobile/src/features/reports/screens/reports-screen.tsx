import { useQuery } from '@tanstack/react-query';

import { describeError } from '@/api/error-messages';
import { ComingSoonCard } from '@/components/coming-soon';
import { Banner, Body, Screen, SectionHeader, StatCard, StatRow } from '@/components/ui';
import { Capability, useCan } from '@/features/auth/capabilities';
import { listJobs } from '@/features/jobs/api';
import { listRejectedEvents, listStaffSessions } from '@/features/timekeeping/api';

/** Totals only: each request asks for one row and reads the server's `count`. */
function useCount(key: string, fetcher: () => Promise<{ count: number }>, enabled: boolean) {
  return useQuery({
    queryKey: ['reports', key],
    queryFn: async () => (await fetcher()).count,
    enabled,
  });
}

/**
 * Company-wide figures that existing endpoints report exactly. Charts and
 * trends need reporting endpoints that do not exist yet, so they are shown
 * as explicit placeholders, never with sample numbers.
 */
export function ReportsScreen() {
  const can = useCan();
  const allowed = can(Capability.attendanceViewAny);
  const clockedIn = useCount(
    'open-sessions',
    () => listStaffSessions('all', { session_status: 'open', page_size: 1 }),
    allowed,
  );
  const review = useCount(
    'needs-review',
    () => listStaffSessions('needs_review', { page_size: 1 }),
    allowed,
  );
  const refused = useCount('refused', () => listRejectedEvents({ page_size: 1 }), allowed);
  const activeJobs = useCount(
    'active-jobs',
    () => listJobs({ status: 'active', page_size: 1 }),
    allowed && can(Capability.jobsViewAny),
  );

  if (!allowed) {
    return (
      <Screen>
        <Banner tone="danger">Reports are available to Managers and Admins.</Banner>
      </Screen>
    );
  }
  const error = [clockedIn, review, refused, activeJobs].find((q) => q.error)?.error;
  const refreshing = [clockedIn, review, refused, activeJobs].some((q) => q.isRefetching);

  return (
    <Screen
      refreshing={refreshing}
      onRefresh={() => [clockedIn, review, refused, activeJobs].forEach((q) => void q.refetch())}
    >
      {error ? <Banner tone="danger">{describeError(error)}</Banner> : null}
      <SectionHeader>Right now</SectionHeader>
      <StatRow>
        <StatCard testID="stat-clocked-in" value={clockedIn.data ?? null} label="Clocked in now" />
        <StatCard testID="stat-active-jobs" value={activeJobs.data ?? null} label="Active jobs" />
      </StatRow>
      <StatRow>
        <StatCard testID="stat-needs-review" value={review.data ?? null} label="Needs review" />
        <StatCard testID="stat-refused" value={refused.data ?? null} label="Refused punches" />
      </StatRow>
      <Body muted>Live counts from attendance and jobs. Pull down to refresh.</Body>

      <SectionHeader>Trends</SectionHeader>
      <ComingSoonCard
        testID="reports-hours-chart"
        title="Hours per week"
        message="Crew hours by week need reporting that is not available yet. No figures are shown until they can be calculated from real attendance."
      />
      <ComingSoonCard
        testID="reports-highlights"
        title="Highlights"
        message="Period comparisons and overtime summaries will appear here."
      />
    </Screen>
  );
}
