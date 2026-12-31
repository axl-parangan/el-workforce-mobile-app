import { apiRequest } from '@/api/client';
import { fetchAllPages, paginatedSchema, withQuery } from '@/api/pagination';

import {
  assignmentSchema,
  assignResponseSchema,
  employeeOptionSchema,
  jobClientChangeSchema,
  jobNoteSchema,
  jobNotesSchema,
  jobSchema,
  type ClientChangeInput,
  type JobInput,
} from './schemas';

// --- Jobs ------------------------------------------------------------------------

export function listJobs(params: {
  search?: string;
  status?: string;
  managed_by_me?: boolean;
  assigned_to_me?: boolean;
  client_id?: number;
  kind?: string;
  client_pending?: boolean;
  page?: number;
  page_size?: number;
}) {
  return apiRequest(withQuery('/jobs/', params), { schema: paginatedSchema(jobSchema) });
}

/** Every job the user may see (Employees: assigned plus the ones they created). */
export function listAllVisibleJobs() {
  return fetchAllPages('/jobs/', jobSchema);
}

/** All jobs the user is actively assigned to (cached offline). */
export function listAllAssignedJobs() {
  return fetchAllPages('/jobs/', jobSchema, { assigned_to_me: true });
}

export function getJob(id: number) {
  return apiRequest(`/jobs/${id}/`, { schema: jobSchema });
}

export function createJob(input: JobInput) {
  return apiRequest('/jobs/', { method: 'POST', body: input, schema: jobSchema });
}

export function updateJob(id: number, input: JobInput) {
  return apiRequest(`/jobs/${id}/`, { method: 'PATCH', body: input, schema: jobSchema });
}

/**
 * Changes a job's client and kind (the only way after creation; audited). The body is the full
 * target state. Online only: the server decides every rule and its refusals are shown as they are.
 */
export function changeJobClient(jobId: number, input: ClientChangeInput) {
  return apiRequest(`/jobs/${jobId}/client/`, { method: 'PUT', body: input, schema: jobSchema });
}

/** A job's client and kind history, newest first. */
export function listJobClientChanges(jobId: number) {
  return apiRequest(withQuery(`/jobs/${jobId}/client-changes/`, { page_size: 100 }), {
    schema: paginatedSchema(jobClientChangeSchema),
  });
}

export function designateLeadHand(jobId: number, employeeId: number | null) {
  return apiRequest(`/jobs/${jobId}/lead-hand/`, {
    method: 'PUT',
    body: { employee_id: employeeId },
    schema: jobSchema,
  });
}

// --- Assignments -------------------------------------------------------------------

export function listJobAssignments(jobId: number, status: 'active' | 'all' = 'active') {
  return fetchAllPages(`/jobs/${jobId}/assignments/`, assignmentSchema, { status });
}

/** The caller's own active assignments: the offline source for clock-in. */
export function listAllMyAssignments() {
  return fetchAllPages('/assignments/mine/', assignmentSchema, { status: 'active' });
}

export function listMyAssignmentHistory() {
  return fetchAllPages('/assignments/mine/', assignmentSchema, { status: 'all' });
}

export function assignEmployees(
  jobId: number,
  body: { employee_ids: number[]; start_date?: string | null; end_date?: string | null },
) {
  return apiRequest(`/jobs/${jobId}/assignments/`, {
    method: 'POST',
    body,
    schema: assignResponseSchema,
  });
}

/**
 * A LeadHand joins a job as an ordinary crew member (online only). Same
 * response shape as bulk assignment, with one result for the caller.
 */
export function selfAssign(jobId: number) {
  return apiRequest(`/jobs/${jobId}/assignments/self/`, {
    method: 'POST',
    body: {},
    schema: assignResponseSchema,
  });
}

export function updateAssignmentDates(
  id: number,
  body: { start_date?: string | null; end_date?: string | null },
) {
  return apiRequest(`/assignments/${id}/`, { method: 'PATCH', body, schema: assignmentSchema });
}

export function endAssignment(id: number, endDate?: string) {
  return apiRequest(`/assignments/${id}/end/`, {
    method: 'POST',
    body: endDate ? { end_date: endDate } : {},
    schema: assignmentSchema,
  });
}

export function cancelAssignment(id: number) {
  return apiRequest(`/assignments/${id}/cancel/`, {
    method: 'POST',
    body: {},
    schema: assignmentSchema,
  });
}

// --- Employees (Managers and Admins) -------------------------------------------------

export function searchEmployees(params: { search?: string; role?: string; is_active?: boolean }) {
  return apiRequest(withQuery('/workforce/employees/', { ...params, page_size: 50 }), {
    schema: paginatedSchema(employeeOptionSchema),
  });
}

// --- Notes (ADR 017): online only; reading is cached by the hook --------------------------

export function listJobNotes(jobId: number) {
  return apiRequest(withQuery(`/jobs/${jobId}/notes/`, { page_size: 100 }), {
    schema: jobNotesSchema,
  });
}

export function addJobNote(jobId: number, text: string) {
  return apiRequest(`/jobs/${jobId}/notes/`, {
    method: 'POST',
    body: { text },
    schema: jobNoteSchema,
  });
}

/** `version` is the version the edit started from; the server refuses a stale one. */
export function editJobNote(jobId: number, noteId: number, text: string, version: number) {
  return apiRequest(`/jobs/${jobId}/notes/${noteId}/`, {
    method: 'PATCH',
    body: { text, version },
    schema: jobNoteSchema,
  });
}

export function deleteJobNote(jobId: number, noteId: number) {
  return apiRequest(`/jobs/${jobId}/notes/${noteId}/`, { method: 'DELETE' });
}
