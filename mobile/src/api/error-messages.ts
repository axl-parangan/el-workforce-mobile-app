import { ApiError, NetworkError, ResponseValidationError, UserFacingError } from './errors';
import { TERMS } from '@/i18n/labels';

/** Friendly wording for server error codes the user can act on. */
const CODE_MESSAGES: Record<string, string> = {
  no_active_account: 'Email or password is incorrect.',
  no_active_assignment: 'You are not assigned to this job.',
  assignment_not_in_effect: 'Your assignment to this job is not in effect today.',
  job_not_active: 'This job is not active.',
  employee_inactive: 'This employee is inactive.',
  already_clocked_in: 'Already clocked in to another session.',
  no_open_session: 'There is no open session to clock out of.',
  workday_finished:
    "Your workday is already finished, so you can't clock in again today. Tell your Manager if this is a mistake.",
  workday_already_finished: 'This workday was already finished.',
  open_session_on_other_job: 'The open session is on a different job.',
  not_job_lead_hand: 'You do not manage this job.',
  admin_entry_not_current:
    'This entry is too old to record directly. Open the session and use Request correction (Managers and Admins: Correct this session).',
  cannot_review_own_timesheet: 'You cannot review your own timesheet.',
  field_not_editable: 'You are not allowed to change some of these fields.',
  job_not_editable: 'You are not allowed to edit this job.',
  job_not_assignable: 'This job does not accept new assignments.',
  not_eligible_lead_hand: `Only an active ${TERMS.crewLeader} can lead a job.`,
  assignment_not_active: 'This assignment is no longer active.',
  assignment_has_sessions: 'This assignment has attendance. End it instead of cancelling.',
  end_date_in_future: 'The end date cannot be in the future.',
  client_forbidden: 'You are not allowed to manage clients.',
  client_manager_name_taken: 'This client already has a Client Manager with this name.',
  correction_already_pending:
    'This session already has a correction waiting for a decision. Wait for it, or withdraw it first.',
  correction_not_pending: 'This correction was already decided or withdrawn. Refresh to see it.',
  cannot_correct_own_session:
    'You cannot decide or apply a correction to your own attendance. Another Manager or Admin must do it.',
  correction_not_requester: 'Only the person who asked for this correction can withdraw it.',
  correction_kind_invalid:
    'That kind of correction does not fit this session or day. Closing is for an open session; a clock-out time is for a finished one; a lunch needs a finished session on that day.',
  correction_time_in_future: 'The corrected time cannot be in the future.',
  correction_out_of_order: 'The clock-out must be after the clock-in.',
  correction_changes_work_date:
    "A corrected clock-in must stay on the session's work date. Ask a Manager if it belongs to another day.",
  correction_overlaps_session:
    "That time would overlap another of this employee's sessions. Choose a time that does not.",
  correction_too_long: 'A session cannot be longer than 16 hours.',
  correction_no_change: 'Nothing would change. Choose a different time, travel time or lunch.',
  correction_travel_not_allowed:
    'Travel time is only given for a clock-out time or when closing an open session.',
  session_overlaps_session:
    'This session overlaps another session of the same employee, so its rejection cannot be reversed: the same time would be paid twice. Correct one of them first.',
  session_in_locked_payroll:
    'This session, or its day, is in an approved or paid payroll run, so it can no longer be reviewed or corrected.',
  payroll_run_exists: 'A payroll run already exists for this period.',
  payroll_run_stale: 'Attendance changed since this draft was made. Regenerate it and check again.',
  payroll_period_before_start:
    'Payroll in this app starts later than this period. It was paid before, outside the app.',
  payroll_period_not_ended: 'This pay period has not ended yet, so it cannot be approved.',
};

export function messageForCode(code: string, fallback?: string): string {
  return CODE_MESSAGES[code] ?? fallback ?? 'Something went wrong.';
}

/** A short, user-facing explanation of any error thrown by the API layer. */
export function describeError(error: unknown): string {
  if (error instanceof UserFacingError) return error.message;
  if (error instanceof NetworkError) {
    return 'You are offline or the server cannot be reached. Try again when connected.';
  }
  if (error instanceof ApiError) {
    if (error.code === 'validation_error' && error.details && typeof error.details === 'object') {
      const first = Object.entries(error.details as Record<string, unknown>)[0];
      if (first) {
        const [field, messages] = first;
        const text = Array.isArray(messages) ? String(messages[0]) : String(messages);
        return `${field.replace(/_/g, ' ')}: ${text}`;
      }
    }
    if (error.code === 'correction_already_pending') {
      const blocked = (error.details as { blocked_by?: string } | null | undefined)?.blocked_by;
      if (blocked === 'time_correction') {
        return 'A time correction for this day is waiting for a decision. Change the lunch after it is decided.';
      }
      if (blocked === 'lunch_correction') {
        return 'A lunch change for this day is already waiting for a decision. Wait for it, or withdraw it first.';
      }
    }
    return messageForCode(error.code, error.message);
  }
  if (error instanceof ResponseValidationError) {
    return 'The server sent an unexpected response. Please update the app.';
  }
  return 'Something went wrong.';
}
