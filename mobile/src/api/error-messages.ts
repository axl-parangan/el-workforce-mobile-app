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
  job_not_editable:
    'You are not allowed to change this job. A Crew Leader can change the client only of a client job they lead.',
  client_clear_forbidden:
    'Only a Manager or Admin can remove a job’s client. Choose another client instead.',
  internal_job_has_client:
    'An internal job cannot have a client. Choose “Client job” or no client.',
  client_required: 'Choose an active client to make this job a client job.',
  client_inactive: 'That client is inactive, so it can’t be chosen. Choose an active client.',
  client_change_reason_required:
    'This job has attendance, so a reason is required to change its client or kind. Enter one and try again.',
  job_not_assignable: 'This job does not accept new assignments.',
  note_not_editable: 'You can’t change this note. Your access to this job’s notes may have ended.',
  note_edit_conflict: 'Someone else changed this note.',
  note_deleted: 'This note was deleted.',
  email_taken: 'An account with this email already exists.',
  employee_has_account: 'This employee already has an account.',
  role_not_assignable:
    'You can’t create accounts with that role. Choose Manager, Crew Leader or Worker.',
  invite_not_resendable:
    'This person has already set a password, or is deactivated, so the invitation can’t be resent. Send a password reset instead.',
  password_reset_not_allowed:
    'A password reset needs an active person who has already set a password. Resend the invitation instead.',
  account_management_forbidden: 'Only Admins can invite and manage users.',
  role_not_manageable: 'You can’t manage this kind of account.',
  cannot_manage_own_account: 'You can’t change your own account here.',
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
  correction_no_change:
    'Nothing would change. Choose a different time, travel time, lunch or Client Manager.',
  correction_client_manager_invalid:
    'That Client Manager is not active for this job’s client any more. Choose another.',
  correction_batch_blocked:
    'Nothing was changed: some sessions of this clock-in cannot be corrected.',
  correction_invoice_locked:
    'This session is on an issued invoice, so its Client Manager can’t be changed. An Admin must credit the invoice first.',
  invoice_no_client_manager:
    'This client uses Client Managers, so an invoice needs one. Hours with no Client Manager can’t be invoiced: correct the sessions’ Client Manager, then sign them off again.',
  invoice_manager_invalid: 'That Client Manager does not belong to this client.',
  invoice_nothing_to_bill:
    'This Client Manager has no hours in this pay period, so there is nothing to invoice.',
  invoice_exists:
    'An issued invoice already exists for this client, Client Manager and period. Credit it before making a new one.',
  invoice_not_draft:
    'Only a draft invoice can be changed this way. Refresh to see its current state.',
  invoice_payroll_not_approved:
    'The payroll run for this period must be approved before an invoice can be issued.',
  invoice_blocked:
    'Some job groups are not signed off, or changed since sign-off. Fix them, then refresh the draft.',
  invoice_draft_stale: 'This draft no longer matches the signed-off hours. Refresh it first.',
  invoice_session_already_billed:
    'Some sessions are already on another issued invoice. Credit that invoice first.',
  invoice_not_issued: 'Only an issued invoice can be credited. Refresh to see its current state.',
  invoice_already_credited:
    'This invoice has already been credited. Refresh to see its credit note.',
  job_has_issued_invoice: 'This job is on an issued invoice, so its client can’t be changed.',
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
  job_signoff_required:
    'Some job groups are not signed off, or changed since sign-off. An Admin must sign them off before this run can be approved.',
  signoff_locked:
    'This period’s payroll run is approved or paid, so a sign-off cannot be revoked. Reopen the run first.',
  signoff_group_empty:
    'There are no hours for this job and Client Manager in this pay period, so there is nothing to sign off. Refresh and check again.',
  signoff_not_active: 'This sign-off was already revoked. Refresh to see its current state.',
  payroll_period_not_ended: 'This pay period has not ended yet, so it cannot be approved.',
};

const BLOCKED_REASONS: Record<string, string> = {
  cannot_correct_own_session: 'your own session',
  correction_already_pending: 'a Client Manager change is already waiting',
  correction_kind_invalid: 'its client does not use Client Managers',
  correction_client_manager_invalid: 'that Client Manager is not active for its client',
  correction_invoice_locked: 'it is on an issued invoice, or the move is onto one',
};

/** "Nothing was changed. Blocked: Ana (your own session); Bo (…)." from the 409's details. */
function describeBatchBlocked(details: unknown): string {
  const blocked = (details as { blocked?: unknown } | null | undefined)?.blocked;
  const entries = Array.isArray(blocked)
    ? blocked.flatMap((item) => {
        const entry = item as { employee?: { name?: string }; code?: string };
        return entry.employee?.name
          ? [
              `${entry.employee.name} (${BLOCKED_REASONS[entry.code ?? ''] ?? 'it cannot be corrected'})`,
            ]
          : [];
      })
    : [];
  return entries.length
    ? `Nothing was changed. Blocked: ${entries.join('; ')}.`
    : CODE_MESSAGES.correction_batch_blocked!;
}

/**
 * The result of crediting with "reissue": the credit stands even when the new draft was refused.
 * ``refusal`` is the server's ``{code, message}``; its message is shown as it is, with a plain
 * fallback for codes the app knows.
 */
export function describeReissueRefusal(
  refusal: { code: string; message?: string } | null | undefined,
): string | null {
  if (!refusal) return null;
  const why = refusal.message || messageForCode(refusal.code, 'The new draft could not be built.');
  return `The invoice was credited, but a new draft could not be made: ${why}`;
}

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
    if (error.code === 'correction_batch_blocked') return describeBatchBlocked(error.details);
    if (error.code === 'correction_already_pending') {
      const blocked = (error.details as { blocked_by?: string } | null | undefined)?.blocked_by;
      if (blocked === 'time_correction') {
        return 'A time correction for this day is waiting for a decision. Change the lunch after it is decided.';
      }
      if (blocked === 'client_manager_correction') {
        return 'A Client Manager change for this session is already waiting for a decision. Wait for it, or withdraw it first.';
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
