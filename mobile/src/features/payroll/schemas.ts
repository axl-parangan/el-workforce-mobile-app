import { z } from 'zod';

/** Mirrors docs/api/payroll.md. Decimals are strings (hours 4 dp, money 2 dp). */

const int = z.number().int();
const person = z.object({ id: int, name: z.string() }).nullable();

const totals = {
  elapsed_seconds: int,
  lunch_deduction_seconds: int,
  travel_seconds: int,
  payable_seconds: int,
  hours_paid: z.string(),
  gross_pay: z.string(),
  adjustment_amount: z.string(),
  final_amount: z.string(),
};

export const totalsSchema = z.object(totals);
export type PayrollTotals = z.infer<typeof totalsSchema>;

/** One line (session) of a day: effective times (company time), its job and its own figures. */
export const daySessionSchema = z.object({
  session_id: int,
  job_id: int,
  job_number: z.string(),
  client_name: z.string(),
  clock_in: z.string().nullable(),
  clock_out: z.string().nullable(),
  corrected: z.boolean(),
  ...totals,
});
export type DaySession = z.infer<typeof daySessionSchema>;

const daySchema = z.object({
  work_date: z.string(),
  is_prior_period: z.boolean(),
  ...totals,
  warnings: z.array(z.string()),
  /** Missing from older servers. */
  sessions: z.array(daySessionSchema).optional().catch([]).default([]),
});

const jobSchema = z.object({
  job_id: int,
  job_number: z.string(),
  client_name: z.string(),
  ...totals,
});

export const employeeSummarySchema = z.object({
  employee_id: int,
  employee_name: z.string(),
  hourly_rates: z.array(z.string()),
  ...totals,
  jobs: z.array(jobSchema),
  days: z.array(daySchema),
});
export type EmployeeSummary = z.infer<typeof employeeSummarySchema>;

/** The job view: one group per (job, client manager). The manager is null until captured. */
export const jobGroupSchema = z.object({
  job_id: int,
  job_number: z.string(),
  client_id: int.nullable().optional().default(null),
  client_name: z.string(),
  client_manager: person.optional().default(null),
  /** Whether the client uses Client Managers: a null manager then reads "No Client Manager". */
  client_uses_client_managers: z.boolean().optional().catch(false),
  ...totals,
  employees: z.array(
    z.object({
      employee_id: int,
      employee_name: z.string(),
      ...totals,
      days: z.array(
        z.object({
          work_date: z.string(),
          is_prior_period: z.boolean(),
          ...totals,
          /** The employee-day's warnings (all its jobs). Missing from older servers. */
          warnings: z.array(z.string()).optional().catch([]).default([]),
          sessions: z.array(daySessionSchema),
        }),
      ),
    }),
  ),
});
export type JobGroup = z.infer<typeof jobGroupSchema>;

const warningEntrySchema = z.object({
  employee_id: int,
  employee_name: z.string(),
  work_date: z.string(),
  warnings: z.array(z.string()),
});

const exclusionSchema = z.object({
  employee_id: int,
  employee_name: z.string(),
  work_date: z.string(),
  reasons: z.array(z.string()),
  reason_labels: z.array(z.string()),
  incomplete_reasons: z.array(z.string()),
  incomplete_labels: z.array(z.string()),
});
export type Exclusion = z.infer<typeof exclusionSchema>;

const summary = {
  period_start: z.string(),
  period_end: z.string(),
  employees: z.array(employeeSummarySchema),
  /** Missing from older servers. */
  jobs: z.array(jobGroupSchema).optional().catch([]).default([]),
  totals: totalsSchema,
  warnings: z.array(warningEntrySchema),
  /** Drafts and previews only; absent for approved and paid runs. */
  excluded: z.array(exclusionSchema).optional(),
};

export const previewSchema = z.object(summary);
export type PayrollPreview = z.infer<typeof previewSchema>;

export const runStatusSchema = z.enum(['draft', 'approved', 'paid', 'cancelled']);
export type RunStatus = z.infer<typeof runStatusSchema>;

const runBase = {
  id: int,
  period_start: z.string(),
  period_end: z.string(),
  status: runStatusSchema,
  created_by: person,
  created_at: z.string(),
  approved_by: person,
  approved_at: z.string().nullable(),
  paid_at: z.string().nullable(),
  approvable_from: z.string(),
};

export const runEventSchema = z.object({
  id: int,
  action: z.string(),
  user: person,
  at: z.string(),
  reason: z.string(),
  summary_totals: z.object({
    line_count: int,
    payable_hours: z.string(),
    final_amount: z.string(),
  }),
});
export type RunEvent = z.infer<typeof runEventSchema>;

export const runDetailSchema = z.object({
  ...runBase,
  ...summary,
  events: z.array(runEventSchema),
});
export type RunDetail = z.infer<typeof runDetailSchema>;

export const periodsSchema = z.object({
  today: z.string(),
  results: z.array(
    z.object({
      period_start: z.string(),
      period_end: z.string(),
      is_current: z.boolean(),
      has_ended: z.boolean(),
      // False for a period before the payroll start date: paid outside this system, so
      // no run can be created or previewed. Older servers omit it.
      available: z.boolean().optional().catch(true).default(true),
      run: z.object({ id: int, status: runStatusSchema }).nullable(),
    }),
  ),
});
export type PayPeriods = z.infer<typeof periodsSchema>;
export type PayPeriodRow = PayPeriods['results'][number];

export const RUN_STATUS_LABELS: Record<RunStatus, string> = {
  draft: 'Draft',
  approved: 'Approved',
  paid: 'Paid',
  cancelled: 'Cancelled',
};

export const WARNING_LABELS: Record<string, string> = {
  travel_over_3h: 'Travel over 3 h',
  payable_over_14h: 'Over 14 payable hours',
  session_over_16h: 'A session over 16 h',
  lunch_not_fully_deducted: 'Lunch not fully deducted',
};

export const EVENT_LABELS: Record<string, string> = {
  created: 'Created',
  regenerated: 'Regenerated',
  approved: 'Approved',
  reopened: 'Reopened',
  paid: 'Marked paid',
  cancelled: 'Cancelled',
};
