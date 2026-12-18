import { apiDownloadText, apiRequest } from '@/api/client';
import { withQuery } from '@/api/pagination';

import { periodsSchema, previewSchema, runDetailSchema, signoffSchema } from './schemas';

// Payroll is online only (Managers and Admins, payroll.manage). Nothing is queued.

export type RunAction = 'regenerate' | 'approve' | 'mark-paid' | 'cancel';
export type ExportKind = 'summary' | 'detail' | 'timelog';

export function listPeriods(around?: string) {
  return apiRequest(withQuery('/payroll/periods/', { around }), { schema: periodsSchema });
}

export function getPreview(periodStart: string) {
  return apiRequest(withQuery('/payroll/preview/', { period_start: periodStart }), {
    schema: previewSchema,
  });
}

export function getRun(id: number) {
  return apiRequest(`/payroll/runs/${id}/`, { schema: runDetailSchema });
}

export function createRun(periodStart: string) {
  return apiRequest('/payroll/runs/', {
    method: 'POST',
    body: { period_start: periodStart },
    schema: runDetailSchema,
  });
}

export function runAction(id: number, action: RunAction) {
  return apiRequest(`/payroll/runs/${id}/${action}/`, {
    method: 'POST',
    body: {},
    schema: runDetailSchema,
  });
}

export function reopenRun(id: number, reason: string) {
  return apiRequest(`/payroll/runs/${id}/reopen/`, {
    method: 'POST',
    body: { reason },
    schema: runDetailSchema,
  });
}

export function exportPath(id: number, kind: ExportKind): string {
  return `/payroll/runs/${id}/export/?kind=${kind}`;
}

/** The run as CSV text (UTF-8, byte-order mark removed) and its file name. */
export function exportRunCsv(id: number, kind: ExportKind) {
  return apiDownloadText(exportPath(id, kind));
}

/** Admins only (`payroll.sign_off_jobs`). `clientManagerId` null is the "No Client Manager" group. */
export function signOffGroup(input: {
  jobId: number;
  clientManagerId: number | null;
  periodStart: string;
}) {
  return apiRequest('/payroll/signoffs/', {
    method: 'POST',
    body: {
      job_id: input.jobId,
      client_manager_id: input.clientManagerId,
      period_start: input.periodStart,
    },
    schema: signoffSchema,
  });
}

export function revokeSignOff(id: number, reason: string) {
  return apiRequest(`/payroll/signoffs/${id}/revoke/`, {
    method: 'POST',
    body: { reason },
    schema: signoffSchema,
  });
}
