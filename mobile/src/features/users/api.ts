import { apiRequest } from '@/api/client';
import { paginatedSchema, withQuery } from '@/api/pagination';

import { employeeWithoutLoginSchema, issuedSchema, userSchema, type InviteInput } from './schemas';

// Online only: Admins manage users on the server.

export function listUsers(params: { search?: string; page_size?: number }) {
  return apiRequest(withQuery('/accounts/users/', params), {
    schema: paginatedSchema(userSchema),
  });
}

export function inviteUser(input: InviteInput) {
  return apiRequest('/accounts/users/', { method: 'POST', body: input, schema: issuedSchema });
}

export function resendInvite(id: number) {
  return apiRequest(`/accounts/users/${id}/resend-invite/`, {
    method: 'POST',
    schema: issuedSchema,
  });
}

export function sendPasswordReset(id: number) {
  return apiRequest(`/accounts/users/${id}/password-reset/`, {
    method: 'POST',
    schema: issuedSchema,
  });
}

export function deactivateUser(id: number) {
  return apiRequest(`/accounts/users/${id}/deactivate/`, { method: 'POST', schema: userSchema });
}

export function reactivateUser(id: number) {
  return apiRequest(`/accounts/users/${id}/reactivate/`, { method: 'POST', schema: userSchema });
}

export function listEmployeesWithoutLogin(params: { search?: string; page_size?: number }) {
  return apiRequest(withQuery('/accounts/employees-without-login/', params), {
    schema: paginatedSchema(employeeWithoutLoginSchema),
  });
}
