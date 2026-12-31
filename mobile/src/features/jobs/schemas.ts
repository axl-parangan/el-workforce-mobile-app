import { z } from 'zod';

/** Mirrors docs/api/jobs.md. Decimals arrive as strings. */
export const jobStatusSchema = z.enum(['planned', 'active', 'on_hold', 'completed', 'cancelled']);
export type JobStatus = z.infer<typeof jobStatusSchema>;

export const JOB_STATUS_LABELS: Record<JobStatus, string> = {
  planned: 'Planned',
  active: 'Active',
  on_hold: 'On hold',
  completed: 'Completed',
  cancelled: 'Cancelled',
};

const personSchema = z.object({ id: z.number().int(), name: z.string() }).nullable();

/** The job's client, as the API sends it (names only, never contact details). */
export const jobClientSchema = z.object({
  id: z.number().int(),
  name: z.string(),
  uses_client_managers: z.boolean(),
});

/** An active Client Manager of a job's client: `{id, name}` only (ADR 012, K7). */
export const clientManagerOptionSchema = z.object({ id: z.number().int(), name: z.string() });
export type ClientManagerOption = z.infer<typeof clientManagerOptionSchema>;

// Both are missing from older servers and from cache entries written by older app versions: that
// means "no Client Manager question", never an error.
const clientFields = {
  client: jobClientSchema.nullable().optional().catch(undefined),
  client_managers: z.array(clientManagerOptionSchema).optional().catch(undefined),
};

export const jobKindSchema = z.enum(['client', 'internal']);
export type JobKind = z.infer<typeof jobKindSchema>;

export const JOB_KIND_LABELS: Record<JobKind, string> = {
  client: 'Client job',
  internal: 'Internal job',
};

export const jobSchema = z.object({
  id: z.number().int(),
  job_number: z.string(),
  name: z.string(),
  address: z.string(),
  status: jobStatusSchema,
  start_date: z.string().nullable(),
  end_date: z.string().nullable(),
  geofence: z.object({
    configured: z.boolean(),
    latitude: z.string().nullable(),
    longitude: z.string().nullable(),
    radius_meters: z.number().int().nullable(),
  }),
  lead_hand: z.object({ employee_id: z.number().int(), name: z.string() }).nullable(),
  viewer: z.object({
    manages_job: z.boolean(),
    is_lead_hand: z.boolean(),
    my_assignment_id: z.number().int().nullable(),
  }),
  ...clientFields,
  // Phase 2 fields (ADR 012). Older servers and cache entries without them read as a plain,
  // classified-by-default client job, never an error.
  kind: jobKindSchema.optional().catch('client').default('client'),
  client_pending: z.boolean().optional().catch(false).default(false),
  site: z.string().optional().catch('').default(''),
  /** Whether a reason is needed to change the client or kind (null: the viewer can't change it). */
  client_change_requires_reason: z.boolean().nullable().optional().catch(null).default(null),
  /** Job notes (ADR 017): whether the viewer may open them (the server decides), and how many. */
  can_view_notes: z.boolean().optional().catch(false).default(false),
  notes_count: z.number().int().optional().catch(0).default(0),
  created_by: personSchema,
  updated_by: personSchema,
  created_at: z.string(),
  updated_at: z.string(),
});
export type Job = z.infer<typeof jobSchema>;

export const assignmentStatusSchema = z.enum(['active', 'ended', 'cancelled']);
export type AssignmentStatus = z.infer<typeof assignmentStatusSchema>;

export const assignmentSchema = z.object({
  id: z.number().int(),
  job: z.object({
    id: z.number().int(),
    job_number: z.string(),
    name: z.string(),
    ...clientFields,
  }),
  employee: z.object({
    id: z.number().int(),
    name: z.string(),
    employee_number: z.string().nullable(),
    has_account: z.boolean(),
  }),
  status: assignmentStatusSchema,
  start_date: z.string().nullable(),
  end_date: z.string().nullable(),
  is_lead_hand: z.boolean(),
  assigned_at: z.string(),
  assigned_by: personSchema,
  updated_at: z.string(),
});
export type Assignment = z.infer<typeof assignmentSchema>;

export const assignResponseSchema = z.object({
  job: z.object({ id: z.number().int(), job_number: z.string() }),
  results: z.array(
    z.object({
      employee_id: z.number().int(),
      status: z.enum(['assigned', 'rejected']),
      code: z.string(),
      message: z.string(),
      assignment: assignmentSchema.nullable(),
    }),
  ),
});
export type AssignResponse = z.infer<typeof assignResponseSchema>;

/** Read-only employee list (decision M4). Never includes pay. */
export const employeeOptionSchema = z.object({
  id: z.number().int(),
  name: z.string(),
  employee_number: z.string().nullable(),
  is_active: z.boolean(),
  has_account: z.boolean(),
  account: z.object({ role: z.string(), is_active: z.boolean() }).nullable(),
});
export type EmployeeOption = z.infer<typeof employeeOptionSchema>;

/** Job fields a form may send. */
export type JobInput = Partial<{
  job_number: string;
  name: string;
  address: string;
  start_date: string | null;
  end_date: string | null;
  status: JobStatus;
  latitude: string | null;
  longitude: string | null;
  geofence_radius_meters: number | null;
  lead_hand_id: number | null;
  site: string;
  /** Create only. Never sent by an edit: the client and kind change through `changeJobClient`. */
  client_id: number | null;
  kind: JobKind;
}>;

/** One row of a job's client history (`GET jobs/{id}/client-changes/`). */
export const jobClientChangeSchema = z.object({
  id: z.number().int(),
  old_kind: jobKindSchema,
  new_kind: jobKindSchema,
  old_client: z.object({ id: z.number().int(), name: z.string() }).nullable(),
  new_client: z.object({ id: z.number().int(), name: z.string() }).nullable(),
  changed_by: personSchema,
  changed_at: z.string(),
  reason: z.string(),
});
export type JobClientChange = z.infer<typeof jobClientChangeSchema>;

/** The full target state of `PUT jobs/{id}/client/`. */
export type ClientChangeInput = { kind: JobKind; client_id: number | null; reason: string };

/** One job note (`GET jobs/{id}/notes/`). `can_edit` and `can_delete` are the caller's. */
export const jobNoteSchema = z.object({
  id: z.number().int(),
  text: z.string(),
  author: personSchema,
  created_at: z.string(),
  last_edited_by: personSchema.nullable().optional().default(null),
  last_edited_at: z.string().nullable().optional().default(null),
  version: z.number().int(),
  can_edit: z.boolean(),
  can_delete: z.boolean(),
});
export type JobNote = z.infer<typeof jobNoteSchema>;

export const jobNotesSchema = z.object({
  count: z.number().int(),
  can_add: z.boolean(),
  results: z.array(jobNoteSchema),
});
export type JobNotes = z.infer<typeof jobNotesSchema>;

/** `details` of a 409 `note_edit_conflict`: the note as it is now. */
export const noteConflictSchema = z.object({
  text: z.string(),
  version: z.number().int(),
  edited_by: personSchema.nullable().optional().default(null),
  edited_at: z.string().nullable().optional().default(null),
});
export type NoteConflict = z.infer<typeof noteConflictSchema>;

export const MAX_NOTE_LENGTH = 2000;
