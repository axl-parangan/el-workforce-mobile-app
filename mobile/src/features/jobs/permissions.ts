import { Capability, can } from '@/features/auth/capabilities';
import type { CurrentUser } from '@/features/auth/schemas';

import type { Job, JobStatus } from './schemas';

/** Job statuses that accept new assignments (docs/api/jobs.md, Q8). */
export const ASSIGNABLE_STATUSES: JobStatus[] = ['planned', 'active', 'on_hold'];

/**
 * Which job actions to offer. Mirrors the server rules (docs/api/jobs.md);
 * the API still enforces every one of them. LeadHand rights apply only to
 * jobs they manage (`viewer.manages_job`).
 */
export function jobPermissions(
  user: CurrentUser | null,
  job: Pick<Job, 'viewer' | 'status' | 'kind'>,
) {
  const manages = job.viewer.manages_job;
  const companyWide = can(user, Capability.jobsEditAny);
  return {
    /**
     * Change client (ADR 012, Phase 2). Crew Leaders only on client jobs they manage; Managers and
     * Admins on any job. The server re-checks all of it.
     */
    canChangeClient:
      can(user, Capability.jobsSetClient) && (companyWide || (manages && job.kind !== 'internal')),
    /** Managers and Admins only: switching kind, and clearing a client. */
    canChangeKind: companyWide,
    canClearClient: companyWide,
    canViewClientHistory: can(user, Capability.jobsSetClient) && (companyWide || manages),
    canEdit: companyWide || (can(user, Capability.jobsEditManaged) && manages),
    /** LeadHands may only change name, address and dates (Q3). */
    editsAllFields: companyWide,
    canRecordCrew:
      can(user, Capability.attendanceRecordAny) ||
      (can(user, Capability.attendanceRecordCrew) && manages),
    /** Manager/Admin group punches are online-only (M7); LeadHand ones can be queued. */
    crewPunchesOnlineOnly: can(user, Capability.attendanceRecordAny),
    canViewAssignments:
      can(user, Capability.assignmentsManage) ||
      (can(user, Capability.assignmentsViewCrew) && manages),
    canManageAssignments: can(user, Capability.assignmentsManage),
    canDesignateLeadHand: can(user, Capability.assignmentsManage),
    /** LeadHands join a job as ordinary crew; this never grants its management. */
    canSelfAssign:
      can(user, Capability.assignmentsSelfAssign) &&
      job.viewer.my_assignment_id === null &&
      ASSIGNABLE_STATUSES.includes(job.status),
    canViewAttendance:
      can(user, Capability.attendanceViewAny) ||
      (can(user, Capability.attendanceViewCrew) && manages),
  };
}

export type JobPermissions = ReturnType<typeof jobPermissions>;

/** Fields a LeadHand may send when creating or editing a job (Q3). */
export const LEADHAND_JOB_FIELDS = [
  'job_number',
  'name',
  'address',
  'start_date',
  'end_date',
  'site',
];
