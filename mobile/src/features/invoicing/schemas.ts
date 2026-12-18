import { z } from 'zod';

/**
 * Mirrors docs/api/invoicing.md (ADR 015). **Hours only**: no rate, amount or tax exists, and the
 * app never adds up or rounds hours: every total comes from the server (ADR 015, A3).
 */

const int = z.number().int();
const person = z.object({ id: int, name: z.string() }).nullable();

/** Seconds as stored, plus the server's 2-decimal hours (strings). */
export const figuresSchema = z.object({
  session_count: int.nullable().optional(),
  elapsed_seconds: int,
  lunch_deduction_seconds: int,
  travel_seconds: int,
  payable_seconds: int,
  work_hours: z.string(),
  travel_hours: z.string(),
  total_hours: z.string(),
  lunch_deducted_hours: z.string(),
});
export type Figures = z.infer<typeof figuresSchema>;

export const invoiceKindSchema = z.enum(['invoice', 'credit_note']);
export const invoiceStatusSchema = z.enum(['draft', 'issued', 'credited']);
export type InvoiceStatus = z.infer<typeof invoiceStatusSchema>;

/** What holds an invoice back. Fields beyond `code` depend on it. */
export const blockerSchema = z.object({
  code: z.string(),
  run_status: z.string().nullable().optional(),
  job_id: int.optional(),
  job_number: z.string().optional(),
  client_manager: person.optional(),
  reasons: z.array(z.string()).optional().catch([]).default([]),
  session_count: int.optional(),
  totals: figuresSchema.optional(),
});
export type Blocker = z.infer<typeof blockerSchema>;

const creditLink = z.object({ id: int, number: z.string().nullable() });

/** An invoice without lines: a list row, and the head of the detail. */
export const invoiceHeadSchema = z.object({
  id: int,
  kind: invoiceKindSchema,
  status: invoiceStatusSchema,
  number: z.string().nullable(),
  client: z.object({ id: int, name: z.string() }),
  client_manager: person,
  period_start: z.string(),
  period_end: z.string(),
  totals: figuresSchema,
  created_by: person,
  created_at: z.string().nullable(),
  issued_by: person,
  issued_at: z.string().nullable(),
  /** Originals: the credit note that cancelled them. Credit notes: the invoice they cancel. */
  credited_by: creditLink.extend({ reason: z.string() }).nullable().optional().catch(null),
  credits: creditLink.nullable().optional().catch(null),
  credit_reason: z.string().optional().catch('').default(''),
  /** Issued, uncredited invoices only: why they no longer match the current hours. */
  differs: z.boolean().optional().catch(false).default(false),
  differs_reasons: z.array(z.string()).optional().catch([]).default([]),
});
export type InvoiceHead = z.infer<typeof invoiceHeadSchema>;

export const invoiceLineSchema = figuresSchema.extend({
  session_id: int,
  work_date: z.string(),
  employee_name: z.string(),
  start: z.string().nullable(),
  finish: z.string().nullable(),
  prior_period: z.boolean(),
  corrected: z.boolean().optional().catch(false).default(false),
});
export type InvoiceLine = z.infer<typeof invoiceLineSchema>;

export const invoiceJobSchema = z.object({
  job_id: int,
  job_number: z.string(),
  totals: figuresSchema,
  lines: z.array(invoiceLineSchema),
});
export type InvoiceJob = z.infer<typeof invoiceJobSchema>;

export const invoiceDetailSchema = invoiceHeadSchema.extend({
  payroll_run: z.object({ id: int, status: z.string() }).nullable(),
  sources: z.array(z.object({ signoff_id: int, job_id: int, job_number: z.string() })),
  jobs: z.array(invoiceJobSchema),
  total: figuresSchema,
  /** Drafts only; null for anything else. */
  state: z.enum(['current', 'stale']).nullable(),
  state_reasons: z.array(z.string()),
  blockers: z.array(blockerSchema),
  can_issue: z.boolean(),
});
export type InvoiceDetail = z.infer<typeof invoiceDetailSchema>;

// --- Periods ------------------------------------------------------------------------------------

export const periodsSchema = z.object({
  today: z.string(),
  results: z.array(
    z.object({
      available: z.boolean(),
      period_start: z.string(),
      period_end: z.string(),
      is_current: z.boolean(),
      has_ended: z.boolean(),
      run: z.object({ id: int, status: z.string() }).nullable(),
      invoices: z.object({ draft: int, issued: int }),
    }),
  ),
});
export type InvoicingPeriods = z.infer<typeof periodsSchema>;
export type InvoicingPeriod = InvoicingPeriods['results'][number];

const groupSchema = z.object({
  job_id: int,
  job_number: z.string(),
  client_name: z.string(),
  client_manager: person,
  state: z.string(),
  reasons: z.array(z.string()),
  session_count: int,
  totals: figuresSchema,
});

export const periodRowSchema = z.object({
  client: z.object({ id: int, name: z.string(), uses_client_managers: z.boolean() }),
  client_manager: person,
  invoice_state: z.enum(['none', 'draft', 'issued']),
  invoice: invoiceHeadSchema
    .pick({
      id: true,
      status: true,
      number: true,
      totals: true,
      differs: true,
      differs_reasons: true,
    })
    .extend({
      state: z.enum(['current', 'stale']).nullable(),
      state_reasons: z.array(z.string()),
    })
    .nullable(),
  groups: z.array(groupSchema),
  hours_in_period: figuresSchema,
  blockers: z.array(blockerSchema),
  can_issue: z.boolean(),
  payroll_run_status: z.string().nullable(),
});
export type PeriodRow = z.infer<typeof periodRowSchema>;

export const unbillableSchema = groupSchema.extend({
  reason: z.enum(['no_client_manager', 'no_client', 'internal']),
  fix: z.string(),
});
export type Unbillable = z.infer<typeof unbillableSchema>;

export const periodBillingSchema = z.object({
  period_start: z.string(),
  period_end: z.string(),
  run: z.object({ id: int, status: z.string() }).nullable(),
  rows: z.array(periodRowSchema),
  unbillable: z.array(unbillableSchema),
});
export type PeriodBilling = z.infer<typeof periodBillingSchema>;

// --- Credit ---------------------------------------------------------------------------------------

export const creditResultSchema = z.object({
  credit_note: invoiceDetailSchema,
  credited: invoiceDetailSchema,
  /** With `reissue`: the new draft, or null when it was refused (the credit still stands). */
  draft: invoiceDetailSchema.nullable(),
  refusal: z.object({ code: z.string(), message: z.string() }).nullable(),
});
export type CreditResult = z.infer<typeof creditResultSchema>;
