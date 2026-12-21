/** Payloads shaped exactly like docs/api/invoicing.md (hours only: seconds and 2-decimal hours). */
import type {
  Blocker,
  Figures,
  InvoiceDetail,
  InvoiceJob,
  InvoiceLine,
  PeriodBilling,
  PeriodRow,
} from '@/features/invoicing/schemas';

export function figures(overrides: Partial<Figures> = {}): Figures {
  return {
    session_count: 1,
    elapsed_seconds: 14400,
    lunch_deduction_seconds: 0,
    travel_seconds: 900,
    payable_seconds: 15300,
    work_hours: '4.00',
    travel_hours: '0.25',
    total_hours: '4.25',
    lunch_deducted_hours: '0.00',
    ...overrides,
  };
}

export function line(overrides: Partial<InvoiceLine> = {}): InvoiceLine {
  return {
    ...figures(),
    session_id: 501,
    work_date: '2026-11-24',
    employee_name: 'Ana Crew',
    start: '2026-11-24T08:00:00-05:00',
    finish: '2026-11-24T12:00:00-05:00',
    prior_period: false,
    corrected: false,
    ...overrides,
  };
}

export function job(overrides: Partial<InvoiceJob> = {}): InvoiceJob {
  return {
    job_id: 7,
    job_number: 'J-100',
    totals: figures({
      session_count: 2,
      total_hours: '8.50',
      work_hours: '8.00',
      travel_hours: '0.50',
    }),
    lines: [line(), line({ session_id: 502, employee_name: 'Bo Field' })],
    ...overrides,
  };
}

export function invoice(overrides: Partial<InvoiceDetail> = {}): InvoiceDetail {
  return {
    id: 41,
    kind: 'invoice',
    status: 'draft',
    number: null,
    client: { id: 3, name: 'Acme Construction' },
    client_manager: { id: 9, name: 'Jane Smith' },
    period_start: '2026-11-22',
    period_end: '2026-12-05',
    totals: figures({ session_count: 2, total_hours: '8.50' }),
    created_by: { id: 7, name: 'Ada Admin' },
    created_at: '2026-12-09T10:00:00-05:00',
    issued_by: null,
    issued_at: null,
    credited_by: null,
    credits: null,
    credit_reason: '',
    differs: false,
    differs_reasons: [],
    payroll_run: { id: 5, status: 'approved' },
    sources: [{ signoff_id: 12, job_id: 7, job_number: 'J-100' }],
    jobs: [job()],
    total: figures({
      session_count: 2,
      total_hours: '8.50',
      work_hours: '8.00',
      travel_hours: '0.50',
    }),
    state: 'current',
    state_reasons: [],
    blockers: [],
    can_issue: true,
    ...overrides,
  };
}

export function issued(overrides: Partial<InvoiceDetail> = {}): InvoiceDetail {
  return invoice({
    status: 'issued',
    number: 'INV-2026-0001',
    issued_by: { id: 7, name: 'Ada Admin' },
    issued_at: '2026-12-10T09:00:00-05:00',
    state: null,
    can_issue: false,
    ...overrides,
  });
}

export function blocker(overrides: Partial<Blocker> = {}): Blocker {
  return { code: 'payroll_not_approved', run_status: null, reasons: [], ...overrides };
}

export function row(overrides: Partial<PeriodRow> = {}): PeriodRow {
  return {
    client: { id: 3, name: 'Acme Construction', uses_client_managers: true },
    client_manager: { id: 9, name: 'Jane Smith' },
    invoice_state: 'none',
    invoice: null,
    groups: [],
    hours_in_period: figures({ session_count: 2, total_hours: '8.50' }),
    blockers: [],
    can_issue: false,
    payroll_run_status: 'approved',
    ...overrides,
  };
}

export function draftSummary(overrides: Record<string, unknown> = {}) {
  return {
    id: 41,
    status: 'draft' as const,
    number: null,
    totals: figures({ session_count: 2, total_hours: '8.50' }),
    differs: false,
    differs_reasons: [],
    state: 'current' as const,
    state_reasons: [],
    ...overrides,
  };
}

export function period(overrides: Partial<PeriodBilling> = {}): PeriodBilling {
  return {
    period_start: '2026-11-22',
    period_end: '2026-12-05',
    run: { id: 5, status: 'approved' },
    rows: [],
    unbillable: [],
    ...overrides,
  };
}
