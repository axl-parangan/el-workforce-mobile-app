import { z } from 'zod';

/** Mirrors docs/api/accounts.md (Admins only). */

export const userStatusSchema = z.enum(['invited', 'invite_expired', 'active', 'deactivated']);
export type UserStatus = z.infer<typeof userStatusSchema>;

export const USER_STATUS_LABELS: Record<UserStatus, string> = {
  invited: 'Invited',
  invite_expired: 'Invite expired',
  active: 'Active',
  deactivated: 'Deactivated',
};

export const USER_STATUS_TONES = {
  invited: 'info',
  invite_expired: 'warning',
  active: 'success',
  deactivated: 'neutral',
} as const;

export const userSchema = z.object({
  id: z.number().int(),
  name: z.string(),
  email: z.string(),
  role: z.string(),
  employee_id: z.number().int().nullable(),
  employee_number: z.string().nullable(),
  status: userStatusSchema,
  last_invite_sent: z.string().nullable(),
  last_login: z.string().nullable(),
});
export type AdminUser = z.infer<typeof userSchema>;

/**
 * The answer to an invite, a resend or a password reset: the user plus the single-use link, for
 * the Admin who made the call only. `email_sent` is false when the mail server refused the
 * message; the link is still valid and can be shared.
 */
export const issuedSchema = userSchema.extend({
  invite_url: z.string(),
  expires_at: z.string(),
  email_sent: z.boolean(),
});
export type IssuedInvite = z.infer<typeof issuedSchema>;

export const employeeWithoutLoginSchema = z.object({
  id: z.number().int(),
  name: z.string(),
  employee_number: z.string().nullable(),
});
export type EmployeeWithoutLogin = z.infer<typeof employeeWithoutLoginSchema>;

export const ASSIGNABLE_ROLES = ['manager', 'leadhand', 'worker'] as const;
export type AssignableRole = (typeof ASSIGNABLE_ROLES)[number];

export type InviteInput =
  | {
      email: string;
      role: AssignableRole;
      first_name: string;
      last_name: string;
      hourly_rate: string;
      employee_number?: string;
    }
  | { email: string; role: AssignableRole; employee_id: number };
