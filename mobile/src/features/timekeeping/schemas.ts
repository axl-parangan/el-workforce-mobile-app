import { z } from 'zod';

import { correctionSchema } from '@/features/corrections/schemas';

/** Mirrors docs/api/timekeeping.md. */
const jobRef = z.object({ id: z.number().int(), job_number: z.string(), name: z.string() });
const userRef = z.object({ id: z.number().int(), email: z.string() }).nullable();

export const locationResultSchema = z.object({
  status: z.string(),
  flags: z.array(z.string()),
  requires_review: z.boolean(),
  latitude: z.string().nullable(),
  longitude: z.string().nullable(),
  accuracy_meters: z.string().nullable(),
  distance_meters: z.string().nullable(),
});

const lunchValue = z.enum(['paid', 'unpaid']);

export const itemResultSchema = z.object({
  employee: z.object({ id: z.number().int(), name: z.string() }),
  status: z.enum(['pending', 'accepted', 'rejected']),
  code: z.string(),
  message: z.string(),
  session_id: z.number().int().nullable(),
  punch_id: z.number().int().nullable(),
  processed_at: z.string().nullable(),
  // The workday this clock-out finished. Missing from older servers.
  workday: z.object({ work_date: z.string(), lunch: lunchValue }).nullable().catch(null),
  // Clock-outs: the travel answered (minutes). Missing from older servers.
  travel_minutes: z.number().int().nullable().optional().catch(null),
});
export type ItemResult = z.infer<typeof itemResultSchema>;

export const batchResultSchema = z.object({
  event_id: z.string(),
  batch_id: z.number().int(),
  action_type: z.enum(['clock_in', 'clock_out']),
  source: z.string(),
  job: jobRef,
  performed_by: userRef,
  captured_at: z.string(),
  received_at: z.string(),
  entry_reason: z.string().catch(''),
  location: locationResultSchema,
  results: z.array(itemResultSchema),
  replayed: z.boolean(),
});
export type BatchResult = z.infer<typeof batchResultSchema>;

const punchSchema = z
  .object({
    punch_id: z.number().int(),
    at: z.string(),
    received_at: z.string(),
    event_id: z.string(),
    source: z.string(),
    performed_by: userRef,
    location: locationResultSchema,
  })
  .nullable();

export const sessionSchema = z.object({
  id: z.number().int(),
  employee: z.object({ id: z.number().int(), name: z.string() }),
  job: jobRef,
  work_date: z.string(),
  session_status: z.enum(['open', 'closed']),
  review_status: z.string(),
  exception_flags: z.array(z.string()),
  // The punches as recorded (the original times).
  clock_in: punchSchema,
  clock_out: punchSchema,
  // The times every calculation uses: an approved correction overrides the punch
  // (ADR 013). Missing from older servers; use effectiveClockIn/Out below.
  effective_clock_in_at: z.string().nullable().optional().catch(null),
  effective_clock_out_at: z.string().nullable().optional().catch(null),
  // An approved correction of any kind: times_corrected or lunch_corrected.
  corrected: z.boolean().optional().catch(false),
  // An approved clock_in, clock_out or close_open_session correction changed the times.
  // Missing from older servers: use timesCorrected() below.
  times_corrected: z.boolean().optional().catch(undefined),
  // An approved lunch correction is attached to this session.
  lunch_corrected: z.boolean().optional().catch(false),
  // A lunch correction of this session's day is waiting for a decision.
  lunch_correction_pending: z.boolean().optional().catch(false),
  // The Client Manager the time is for (names only), and the pay-neutral correction flags.
  client_manager: z
    .object({ id: z.number().int(), name: z.string() })
    .nullable()
    .optional()
    .catch(null),
  client_manager_corrected: z.boolean().optional().catch(false),
  client_manager_correction_pending: z.boolean().optional().catch(false),
  // How many sessions this session's clock-in created: more than 1 for a group clock-in.
  clock_in_batch_sessions: z.number().int().nullable().optional().catch(null),
  has_pending_correction: z.boolean().optional().catch(false),
  corrections: z.array(correctionSchema).optional().catch([]),
  duration_seconds: z.number().int().nullable(),
  // Travel answered at the clock-out that closed the session. Missing from older servers.
  travel_minutes: z.number().int().nullable().optional().catch(null),
  reviewed_by: userRef,
  reviewed_at: z.string().nullable(),
  // The finished workday this session belongs to, if any.
  workday: z
    .object({
      finished: z.boolean(),
      // The effective lunch (a correction, else the recorded choice).
      lunch: lunchValue,
      recorded_lunch: lunchValue.nullable().optional().catch(null),
      lunch_was_corrected: z.boolean().optional().catch(false),
      finished_at: z.string().nullable(),
      is_final_session: z.boolean(),
      carries_lunch: z.boolean().optional().catch(false),
    })
    .nullable()
    .catch(null),
});
export type Session = z.infer<typeof sessionSchema>;

export const staffSessionSchema = sessionSchema.extend({
  // unpaid, or the status of the payroll run holding the session. Missing from older servers.
  payroll_status: z.enum(['unpaid', 'draft', 'approved', 'paid']).optional().catch(undefined),
  reviews: z.array(
    z.object({
      id: z.number().int(),
      decision: z.enum(['approved', 'rejected']),
      reason: z.string(),
      reviewed_by: userRef,
      reviewed_at: z.string(),
    }),
  ),
});
export type StaffSession = z.infer<typeof staffSessionSchema>;

export const statusSchema = z.object({
  employee: z.object({ id: z.number().int(), name: z.string() }),
  clocked_in: z.boolean(),
  open_session: sessionSchema.nullable(),
  // Today's (company time) explicitly finished workday.
  finished_workday: z
    .object({ work_date: z.string(), lunch: lunchValue, finished_at: z.string() })
    .nullable()
    .catch(null),
});
export type AttendanceStatus = z.infer<typeof statusSchema>;

export const crewSchema = z.object({
  job: z.object({ id: z.number().int(), job_number: z.string() }),
  crew: z.array(
    z.object({
      employee: z.object({ id: z.number().int(), name: z.string(), has_account: z.boolean() }),
      assignment_id: z.number().int(),
      clocked_in: z.boolean(),
      open_session: z
        .object({ id: z.number().int(), job: jobRef, clock_in_at: z.string().nullable() })
        .nullable(),
    }),
  ),
});
export type Crew = z.infer<typeof crewSchema>;

export const rejectedEventSchema = z.object({
  id: z.number().int(),
  event_id: z.string(),
  action_type: z.string(),
  source: z.string(),
  job: jobRef,
  employee: z.object({ id: z.number().int(), name: z.string() }),
  performed_by: userRef,
  captured_at: z.string(),
  received_at: z.string(),
  code: z.string(),
  message: z.string(),
});
export type RejectedEvent = z.infer<typeof rejectedEventSchema>;

const errorBody = z.object({
  code: z.string(),
  message: z.string(),
  details: z.unknown().optional(),
});

export const syncResponseSchema = z.object({
  results: z.array(
    z.union([
      z.object({ event_id: z.string(), status: z.literal('processed'), batch: batchResultSchema }),
      z.object({
        event_id: z.string().nullable(),
        status: z.enum(['invalid', 'error']),
        error: errorBody,
      }),
    ]),
  ),
});
export type SyncResponse = z.infer<typeof syncResponseSchema>;

/** The effective clock-in: an approved correction, else the punch (older servers). */
export function effectiveClockIn(session: Session): string | null {
  return session.effective_clock_in_at ?? session.clock_in?.at ?? null;
}

/** The effective clock-out: an approved correction, else the punch. Null while open. */
export function effectiveClockOut(session: Session): string | null {
  return session.effective_clock_out_at ?? session.clock_out?.at ?? null;
}

/** Did an approved correction change this session's times? (Older servers: any correction.) */
export function timesCorrected(session: Session): boolean {
  return session.times_corrected ?? session.corrected ?? false;
}
