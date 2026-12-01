import { z } from 'zod';

/** Mirrors docs/api/clients.md. */
export const clientManagerSchema = z.object({
  id: z.number().int(),
  client_id: z.number().int(),
  name: z.string(),
  is_active: z.boolean(),
  /** Only present for `clients.manage` (Managers and Admins). */
  email: z.string().optional(),
  phone: z.string().optional(),
  created_at: z.string(),
  updated_at: z.string(),
});
export type ClientManager = z.infer<typeof clientManagerSchema>;

export const clientSchema = z.object({
  id: z.number().int(),
  name: z.string(),
  is_active: z.boolean(),
  uses_client_managers: z.boolean(),
  active_client_manager_count: z.number().int().nullable(),
  created_at: z.string(),
  updated_at: z.string(),
});
export type Client = z.infer<typeof clientSchema>;

export const clientDetailSchema = clientSchema.extend({
  client_managers: z.array(clientManagerSchema),
});
export type ClientDetail = z.infer<typeof clientDetailSchema>;

/** POST client-managers/: 201 created, or 200 when an inactive name was reactivated. */
export const clientManagerSaveSchema = clientManagerSchema.extend({
  reactivated: z.boolean(),
});
export type ClientManagerSave = z.infer<typeof clientManagerSaveSchema>;

export type ClientInput = {
  name?: string;
  is_active?: boolean;
  uses_client_managers?: boolean;
};

export type ClientManagerInput = {
  name?: string;
  email?: string;
  phone?: string;
  is_active?: boolean;
};

/** `details` of a 409 `client_manager_name_taken`. */
export const nameTakenDetailsSchema = z.object({
  client_manager_id: z.number().int(),
  is_active: z.boolean().optional(),
});
