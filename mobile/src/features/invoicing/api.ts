import { apiDownloadText, apiRequest } from '@/api/client';
import { withQuery } from '@/api/pagination';

import {
  creditResultSchema,
  invoiceDetailSchema,
  periodBillingSchema,
  periodsSchema,
} from './schemas';

// Invoicing is online only (Managers view, Admins manage). Nothing is cached or queued.

export function listPeriods(around?: string) {
  return apiRequest(withQuery('/invoicing/periods/', { around }), { schema: periodsSchema });
}

export function getPeriod(periodStart: string) {
  return apiRequest(`/invoicing/periods/${periodStart}/`, { schema: periodBillingSchema });
}

export function getInvoice(id: number) {
  return apiRequest(`/invoicing/invoices/${id}/`, { schema: invoiceDetailSchema });
}

/** Builds the draft of (client, Client Manager, period), or refreshes it in place. */
export function buildDraft(input: {
  clientId: number;
  clientManagerId: number | null;
  periodStart: string;
}) {
  return apiRequest('/invoicing/drafts/', {
    method: 'POST',
    body: {
      client_id: input.clientId,
      client_manager_id: input.clientManagerId,
      period_start: input.periodStart,
    },
    schema: invoiceDetailSchema,
  });
}

export function refreshDraft(id: number) {
  return apiRequest(`/invoicing/invoices/${id}/refresh/`, {
    method: 'POST',
    body: {},
    schema: invoiceDetailSchema,
  });
}

export function discardDraft(id: number) {
  return apiRequest(`/invoicing/invoices/${id}/`, { method: 'DELETE' });
}

export function issueInvoice(id: number) {
  return apiRequest(`/invoicing/invoices/${id}/issue/`, {
    method: 'POST',
    body: {},
    schema: invoiceDetailSchema,
  });
}

export function creditInvoice(id: number, input: { reason: string; reissue: boolean }) {
  return apiRequest(`/invoicing/invoices/${id}/credit/`, {
    method: 'POST',
    body: input,
    schema: creditResultSchema,
  });
}

/** The invoice's CSV text (byte-order mark removed) and the server's file name. */
export function exportInvoiceCsv(id: number) {
  return apiDownloadText(`/invoicing/invoices/${id}/export/`);
}
