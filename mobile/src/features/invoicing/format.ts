import { describeError } from '@/api/error-messages';
import { ApiError } from '@/api/errors';

import type { Blocker, InvoiceHead, PeriodRow } from './schemas';

export function periodLabel(start: string, end: string): string {
  return `${start} → ${end}`;
}

/** Plain-language invoicing errors; every other code falls back to ``describeError``. */
export function describeInvoicingError(error: unknown): string {
  if (error instanceof ApiError && error.code === 'invoice_exists') {
    const number = (error.details as { number?: string } | undefined)?.number;
    if (number) {
      return `An issued invoice (${number}) already exists for this client, Client Manager and period. Credit it before making a new one.`;
    }
  }
  return describeError(error);
}

export const RUN_LABELS: Record<string, string> = {
  draft: 'Draft',
  approved: 'Approved',
  paid: 'Paid',
  cancelled: 'Cancelled',
};

export function runLabel(status: string | null | undefined): string {
  return status ? (RUN_LABELS[status] ?? status) : 'No run';
}

export const STATUS_LABELS = {
  draft: 'Draft',
  issued: 'Issued',
  credited: 'Credited',
} as const;

export function kindLabel(invoice: Pick<InvoiceHead, 'kind' | 'status'>): string {
  return invoice.kind === 'credit_note' ? 'Credit note' : STATUS_LABELS[invoice.status];
}

export const STALE_REASON_LABELS: Record<string, string> = {
  signoff_replaced: 'a sign-off was signed again',
  signoff_revoked: 'a sign-off was revoked',
  group_changed: 'the hours of a signed-off group changed',
  group_removed: 'a signed-off group has no hours any more',
  group_added: 'a new group was signed off',
  lines_changed: 'its lines changed',
};

export const DIFFERS_REASON_LABELS: Record<string, string> = {
  signoff_revoked: 'a sign-off was revoked',
  signoff_replaced: 'a sign-off was signed again',
  hours_changed: 'the hours of a group changed',
  group_added: 'a group of this manager is not on the invoice',
  group_removed: 'a group on the invoice has no hours any more',
  payroll_reopened: 'the payroll run was reopened',
};

export const GROUP_REASON_LABELS: Record<string, string> = {
  sessions_added: 'a session was added',
  sessions_removed: 'a session was removed',
  hours_changed: 'hours changed',
  group_empty: 'no hours any more',
};

export const UNBILLABLE_LABELS: Record<string, string> = {
  no_client_manager: 'No Client Manager',
  no_client: 'No client',
  internal: 'Internal job',
};

function list(reasons: string[] | undefined, labels: Record<string, string>): string {
  return (reasons ?? []).map((r) => labels[r] ?? r).join('; ');
}

export const describeStale = (reasons: string[] | undefined) => list(reasons, STALE_REASON_LABELS);
export const describeDiffers = (reasons: string[] | undefined) =>
  list(reasons, DIFFERS_REASON_LABELS);

function who(blocker: Blocker): string {
  return `${blocker.job_number ?? 'A job'} · ${blocker.client_manager?.name ?? 'No Client Manager'}`;
}

/** One blocker in plain words. */
export function describeBlocker(blocker: Blocker): string {
  switch (blocker.code) {
    case 'payroll_not_approved':
      return blocker.run_status
        ? `Payroll for this period is ${runLabel(blocker.run_status).toLowerCase()}; it must be approved first.`
        : 'Payroll for this period has no run yet; it must be created and approved first.';
    case 'group_unsigned':
      return `${who(blocker)} is not signed off.`;
    case 'group_stale': {
      const why = list(blocker.reasons, GROUP_REASON_LABELS);
      return `${who(blocker)} changed since it was signed off${why ? ` (${why})` : ''}.`;
    }
    case 'draft_stale': {
      const why = describeStale(blocker.reasons);
      return `This draft is out of date${why ? ` (${why})` : ''}. Refresh it.`;
    }
    default:
      return blocker.code;
  }
}

/** One line for a period row: what blocks it. */
export function blockerSummary(blockers: Blocker[]): string {
  if (blockers.length === 0) return 'Nothing blocks it.';
  const parts: string[] = [];
  const payroll = blockers.find((b) => b.code === 'payroll_not_approved');
  if (payroll) parts.push(payroll.run_status ? `Payroll ${payroll.run_status}` : 'No payroll run');
  const unsigned = blockers.filter((b) => b.code === 'group_unsigned').length;
  if (unsigned) parts.push(`${unsigned} not signed off`);
  const stale = blockers.filter((b) => b.code === 'group_stale').length;
  if (stale) parts.push(`${stale} changed since sign-off`);
  if (blockers.some((b) => b.code === 'draft_stale')) parts.push('Draft out of date');
  return parts.join(' · ');
}

export type Tone = 'success' | 'warning' | 'danger' | 'info' | 'neutral';

/** The badge of a period row (ADR 015). */
export function rowBadge(row: PeriodRow): { label: string; tone: Tone } {
  if (row.invoice_state === 'none') return { label: 'No invoice', tone: 'neutral' };
  if (row.invoice_state === 'issued') {
    return row.invoice?.differs
      ? { label: 'Issued: differs from current hours', tone: 'warning' }
      : { label: `Issued ${row.invoice?.number ?? ''}`.trim(), tone: 'success' };
  }
  if (row.invoice?.state === 'stale') return { label: 'Draft (out of date)', tone: 'warning' };
  return row.blockers.length
    ? { label: 'Draft (blocked)', tone: 'warning' }
    : { label: 'Draft (ready)', tone: 'info' };
}

export function managerName(row: { client_manager: { name: string } | null }): string {
  return row.client_manager?.name ?? 'No Client Manager';
}
