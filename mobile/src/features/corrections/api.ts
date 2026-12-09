import { apiRequest } from '@/api/client';
import { paginatedSchema, withQuery } from '@/api/pagination';

import {
  correctionSchema,
  staffCorrectionDetailSchema,
  staffCorrectionListItemSchema,
  type CorrectionInput,
  type CorrectionStatus,
} from './schemas';

// Corrections are online only: never queued in the outbox (ADR 013).

export function requestCorrection(sessionId: number, input: CorrectionInput) {
  return apiRequest(`/timekeeping/sessions/${sessionId}/corrections/`, {
    method: 'POST',
    body: input,
    schema: correctionSchema,
  });
}

export function withdrawCorrection(id: number) {
  return apiRequest(`/timekeeping/corrections/${id}/withdraw/`, {
    method: 'POST',
    body: {},
    schema: correctionSchema,
  });
}

export function listStaffCorrections(params: { status?: CorrectionStatus } = {}) {
  return apiRequest(withQuery('/staff/attendance/corrections/', { ...params, page_size: 100 }), {
    schema: paginatedSchema(staffCorrectionListItemSchema),
  });
}

export function getStaffCorrection(id: number) {
  return apiRequest(`/staff/attendance/corrections/${id}/`, {
    schema: staffCorrectionDetailSchema,
  });
}

export function decideCorrection(id: number, decision: 'approve' | 'reject', note: string) {
  return apiRequest(`/staff/attendance/corrections/${id}/${decision}/`, {
    method: 'POST',
    body: { decision_note: note },
    schema: correctionSchema,
  });
}

/** A Manager or Admin corrects someone else's session now (recorded as approved by them). */
export function directCorrection(sessionId: number, input: CorrectionInput) {
  return apiRequest(`/staff/attendance/${sessionId}/corrections/`, {
    method: 'POST',
    body: input,
    schema: correctionSchema,
  });
}
