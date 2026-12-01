import { apiRequest } from '@/api/client';
import { paginatedSchema, withQuery } from '@/api/pagination';

import {
  clientDetailSchema,
  clientManagerSaveSchema,
  clientManagerSchema,
  clientSchema,
  type ClientInput,
  type ClientManagerInput,
} from './schemas';

// Online only: client master data is maintained by Managers and Admins.

export function listClients(params: { search?: string; is_active?: boolean; page_size?: number }) {
  return apiRequest(withQuery('/clients/', params), { schema: paginatedSchema(clientSchema) });
}

export function getClient(id: number) {
  return apiRequest(`/clients/${id}/`, { schema: clientDetailSchema });
}

export function createClient(input: ClientInput) {
  return apiRequest('/clients/', { method: 'POST', body: input, schema: clientDetailSchema });
}

export function updateClient(id: number, input: ClientInput) {
  return apiRequest(`/clients/${id}/`, {
    method: 'PATCH',
    body: input,
    schema: clientDetailSchema,
  });
}

/** Creates a Client Manager, or reactivates the client's inactive one with that name. */
export function createClientManager(clientId: number, input: ClientManagerInput) {
  return apiRequest(`/clients/${clientId}/client-managers/`, {
    method: 'POST',
    body: input,
    schema: clientManagerSaveSchema,
  });
}

/** A blank `email` or `phone` clears it: the only way to clear contact details. */
export function updateClientManager(id: number, input: ClientManagerInput) {
  return apiRequest(`/client-managers/${id}/`, {
    method: 'PATCH',
    body: input,
    schema: clientManagerSchema,
  });
}
