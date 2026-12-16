import { z } from 'zod';

/** Mirrors docs/api/timekeeping.md, "Attendance corrections" (ADR 013). */

export const correctionKindSchema = z.enum([
  'clock_in',
  'clock_out',
  'close_open_session',
  'lunch',
  'client_manager',
]);
export type CorrectionKind = z.infer<typeof correctionKindSchema>;

export const correctionStatusSchema = z.enum(['pending', 'approved', 'rejected', 'withdrawn']);
export type CorrectionStatus = z.infer<typeof correctionStatusSchema>;

const managerRef = z.object({ id: z.number().int(), name: z.string() });

const lunchChoice = z.enum(['paid', 'unpaid']);
export type LunchChoice = z.infer<typeof lunchChoice>;

const person = z.object({ id: z.number().int(), name: z.string() }).nullable();

export const correctionSchema = z.object({
  id: z.number().int(),
  session_id: z.number().int(),
  kind: correctionKindSchema,
  /**
   * The effective time being replaced; null for close_open_session. For a lunch correction
   * it is the carrying session's clock-out, used only to say how late the request came.
   */
  original_time: z.string().nullable(),
  /** Null for a lunch correction (it has requested_lunch instead). */
  requested_time: z.string().nullable(),
  /** Lunch corrections only: the lunch asked for, and the effective one when it was asked. */
  requested_lunch: lunchChoice.nullable().optional().catch(null),
  original_lunch: lunchChoice.nullable().optional().catch(null),
  /** Client Manager corrections only: `{id, name}` (names only), else null (ADR 012, Phase 4). */
  requested_client_manager: managerRef.nullable().optional().catch(null),
  original_client_manager: managerRef.nullable().optional().catch(null),
  reason: z.string(),
  travel_minutes: z.number().int().nullable().optional().catch(null),
  status: correctionStatusSchema,
  requested_by: person,
  decided_by: person,
  decided_at: z.string().nullable(),
  decision_note: z.string(),
  created_at: z.string(),
  requested_after_seconds: z.number().int().nullable(),
});
export type Correction = z.infer<typeof correctionSchema>;

export const staffCorrectionDetailSchema = correctionSchema.extend({
  session: z.object({
    id: z.number().int(),
    employee: z.object({ id: z.number().int(), name: z.string() }),
    job: z.object({ id: z.number().int(), job_number: z.string(), name: z.string() }),
    work_date: z.string(),
    session_status: z.enum(['open', 'closed']),
  }),
  late_refused_clock_outs: z.array(
    z.object({ captured_at: z.string(), received_at: z.string(), code: z.string() }),
  ),
});
export type StaffCorrectionDetail = z.infer<typeof staffCorrectionDetailSchema>;

/** A staff list row: the correction plus the session's employee and job. */
export const staffCorrectionListItemSchema = correctionSchema.extend({
  session: z.object({
    id: z.number().int(),
    employee: z.object({ id: z.number().int(), name: z.string() }),
    job: z.object({ id: z.number().int(), job_number: z.string(), name: z.string() }),
    work_date: z.string(),
    session_status: z.enum(['open', 'closed']),
  }),
});

export type CorrectionInput = {
  kind: CorrectionKind;
  /** Every kind except lunch. */
  requested_time?: string;
  /** lunch only. */
  requested_lunch?: LunchChoice;
  /** client_manager only. */
  requested_client_manager_id?: number;
  /** client_manager, direct (Manager/Admin) only: every session of the same clock-in. */
  apply_to_batch?: boolean;
  reason: string;
  /** clock_out and close_open_session only. */
  travel_minutes?: number;
};

export const KIND_LABELS: Record<CorrectionKind, string> = {
  clock_in: 'Clock-in time',
  clock_out: 'Clock-out time',
  close_open_session: 'Close the open session',
  lunch: 'Lunch',
  client_manager: 'Client Manager',
};

export const LUNCH_SHORT: Record<LunchChoice, string> = { paid: 'Paid', unpaid: 'Unpaid' };

/** The result of a crew-wide correction (`apply_to_batch`). */
export const batchCorrectionResultSchema = z.object({
  count: z.number().int(),
  results: z.array(correctionSchema),
  skipped: z
    .array(
      z.object({
        session_id: z.number().int(),
        employee: z.object({ id: z.number().int(), name: z.string() }),
        code: z.string(),
      }),
    )
    .optional()
    .catch([])
    .default([]),
});
export type BatchCorrectionResult = z.infer<typeof batchCorrectionResultSchema>;

export const STATUS_LABELS: Record<CorrectionStatus, string> = {
  pending: 'Waiting for a decision',
  approved: 'Approved',
  rejected: 'Rejected',
  withdrawn: 'Withdrawn',
};
