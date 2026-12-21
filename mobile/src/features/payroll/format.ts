import { describeError } from '@/api/error-messages';
import { ApiError } from '@/api/errors';
import { formatDateTime } from '@/lib/company-time';

import type { PayrollTotals } from './schemas';

/** "$1,234.50" from the API's decimal string (CAD). */
export function money(amount: string): string {
  const [whole, cents = '00'] = amount.replace('-', '').split('.');
  const grouped = whole!.replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  return `${amount.startsWith('-') ? '-' : ''}$${grouped}.${cents}`;
}

/** Whole seconds as hours with 2 decimals: "8.25 h". */
export function hoursFromSeconds(seconds: number): string {
  return `${(seconds / 3600).toFixed(2)} h`;
}

/** Paid hours as stored (4 decimals): "8.2500 h". */
export function paidHours(hours: string): string {
  return `${hours} h`;
}

export function periodLabel(start: string, end: string): string {
  return `${start} → ${end}`;
}

/** Paid hours, then the money when the server sent it ("8.2500 h · $206.25"). Managers get hours. */
export function hoursAndMoney(hours: string, amount: string | undefined): string {
  return amount === undefined ? paidHours(hours) : `${paidHours(hours)} · ${money(amount)}`;
}

/** One line for confirmation dialogs and history. */
export function totalsLine(totals: Pick<PayrollTotals, 'hours_paid' | 'final_amount'>): string {
  return hoursAndMoney(totals.hours_paid, totals.final_amount);
}

/** Plain-language payroll errors; everything else falls back to describeError. */
export function describePayrollError(error: unknown): string {
  if (error instanceof ApiError) {
    const details = (error.details ?? {}) as Record<string, unknown>;
    switch (error.code) {
      case 'payroll_run_stale':
        return 'Attendance changed since this draft was made. Regenerate it and check again.';
      case 'payroll_period_not_ended':
        return typeof details.approvable_from === 'string'
          ? `This period can be approved from ${formatDateTime(details.approvable_from)}.`
          : 'This period has not ended yet, so it cannot be approved.';
      case 'payroll_period_before_start':
        return 'Payroll in this app starts later than this period. It was paid before, outside the app.';
      case 'payroll_run_exists':
        return 'A payroll run already exists for this period. Open it instead.';
      case 'payroll_run_not_draft':
        return 'Only a draft can be changed this way. Refresh to see its current status.';
      case 'payroll_run_not_approved':
        return 'Only an approved run can be marked paid or reopened. Refresh to see its status.';
      case 'job_signoff_required': {
        const groups = Array.isArray(details.groups) ? details.groups.length : null;
        return groups
          ? `${groups} job ${groups === 1 ? 'group is' : 'groups are'} not signed off, or changed since sign-off. An Admin must sign ${groups === 1 ? 'it' : 'them'} off before this run can be approved.`
          : describeError(error);
      }
      case 'session_in_locked_payroll':
        return 'This session is in an approved or paid payroll run, so its review can no longer change.';
    }
  }
  return describeError(error);
}
