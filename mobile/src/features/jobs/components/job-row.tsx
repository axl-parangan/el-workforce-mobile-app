import { ListRow, StatusBadge } from '@/components/ui';

import { JOB_STATUS_LABELS, type Job } from '../schemas';

/** Your relationship to the job, as reported by the server (`viewer`). */
export function jobBadge(job: Job, showUnassigned = false): string | null {
  if (job.viewer.manages_job) return 'You lead';
  if (job.viewer.my_assignment_id !== null) return 'Assigned';
  return showUnassigned ? 'Not assigned' : null;
}

const BADGE_TONE = { 'You lead': 'info', Assigned: 'success', 'Not assigned': 'neutral' } as const;

export function JobRow({
  job,
  onPress,
  showUnassigned = false,
}: {
  job: Job;
  onPress: () => void;
  showUnassigned?: boolean;
}) {
  const details = [JOB_STATUS_LABELS[job.status], job.address].filter(Boolean).join(' · ');
  const badge = jobBadge(job, showUnassigned);
  return (
    <ListRow
      testID={`job-${job.id}`}
      title={`${job.job_number} · ${job.name}`}
      subtitle={details}
      onPress={onPress}
      chevron
      right={
        badge ? (
          <StatusBadge label={badge} tone={BADGE_TONE[badge as keyof typeof BADGE_TONE]} />
        ) : undefined
      }
    />
  );
}
