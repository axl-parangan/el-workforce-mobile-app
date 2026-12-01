import { ApiError } from '@/api/errors';

import {
  nameTakenDetailsSchema,
  type ClientDetail,
  type ClientInput,
  type ClientManager,
  type ClientManagerInput,
} from './schemas';

// --- Clients ---------------------------------------------------------------------------

export type ClientFormValues = { name: string; uses_client_managers: boolean; is_active: boolean };
export type ClientFormErrors = Partial<Record<'name', string>>;

export const EMPTY_CLIENT_FORM: ClientFormValues = {
  name: '',
  uses_client_managers: false,
  is_active: true,
};

export function formFromClient(client: ClientDetail): ClientFormValues {
  return {
    name: client.name,
    uses_client_managers: client.uses_client_managers,
    is_active: client.is_active,
  };
}

/**
 * Validates the client form and builds the request body. For edits, only
 * changed fields are sent. The server re-validates everything.
 */
export function validateClientForm(
  values: ClientFormValues,
  initial?: ClientFormValues,
): { input: ClientInput; errors: ClientFormErrors } {
  const errors: ClientFormErrors = {};
  const name = values.name.trim();
  if (!name) errors.name = 'Enter a name.';
  else if (name.length > 200) errors.name = 'Use at most 200 characters.';

  const input: ClientInput = {
    name,
    uses_client_managers: values.uses_client_managers,
    is_active: values.is_active,
  };
  if (initial) {
    if (name === initial.name.trim()) delete input.name;
    if (values.uses_client_managers === initial.uses_client_managers) {
      delete input.uses_client_managers;
    }
    if (values.is_active === initial.is_active) delete input.is_active;
  }
  return { input, errors };
}

// --- Client Managers ----------------------------------------------------------------------

export type ClientManagerFormValues = {
  name: string;
  email: string;
  phone: string;
  is_active: boolean;
};
export type ClientManagerFormErrors = Partial<Record<'name' | 'email' | 'phone', string>>;

export const EMPTY_CLIENT_MANAGER_FORM: ClientManagerFormValues = {
  name: '',
  email: '',
  phone: '',
  is_active: true,
};

export function formFromClientManager(manager: ClientManager): ClientManagerFormValues {
  return {
    name: manager.name,
    email: manager.email ?? '',
    phone: manager.phone ?? '',
    is_active: manager.is_active,
  };
}

const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

/**
 * Validates the Client Manager form and builds the request body.
 *
 * - Creating: blank email or phone are sent as blank. If the name reactivates an
 *   inactive Client Manager, blank values keep its saved details (D2).
 * - Editing: only changed fields are sent, and an emptied email or phone is
 *   sent as `""`, which clears it.
 */
export function validateClientManagerForm(
  values: ClientManagerFormValues,
  initial?: ClientManagerFormValues,
): { input: ClientManagerInput; errors: ClientManagerFormErrors } {
  const errors: ClientManagerFormErrors = {};
  const name = values.name.trim();
  const email = values.email.trim();
  const phone = values.phone.trim();
  if (!name) errors.name = 'Enter a name.';
  else if (name.length > 200) errors.name = 'Use at most 200 characters.';
  if (email && !EMAIL.test(email)) errors.email = 'Enter a valid email address, or leave it empty.';
  if (phone.length > 40) errors.phone = 'Use at most 40 characters.';

  if (!initial) return { input: { name, email, phone }, errors };

  const input: ClientManagerInput = {};
  if (name !== initial.name.trim()) input.name = name;
  if (email !== initial.email.trim()) input.email = email;
  if (phone !== initial.phone.trim()) input.phone = phone;
  if (values.is_active !== initial.is_active) input.is_active = values.is_active;
  return { input, errors };
}

/** A 409 `client_manager_name_taken`, with the record that already has the name. */
export function nameTaken(
  error: unknown,
): { clientManagerId: number; isActive: boolean | undefined } | null {
  if (!(error instanceof ApiError) || error.code !== 'client_manager_name_taken') return null;
  const parsed = nameTakenDetailsSchema.safeParse(error.details);
  if (!parsed.success) return null;
  return { clientManagerId: parsed.data.client_manager_id, isActive: parsed.data.is_active };
}
