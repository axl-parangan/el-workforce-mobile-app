import { TERMS } from '@/i18n/labels';

import type { AssignableRole, InviteInput } from './schemas';

export const ROLE_CHOICES: { value: AssignableRole; label: string }[] = [
  { value: 'manager', label: 'Manager' },
  { value: 'leadhand', label: TERMS.crewLeader },
  { value: 'worker', label: 'Worker' },
];

export type UserFormValues = {
  mode: 'new' | 'existing';
  email: string;
  role: AssignableRole;
  first_name: string;
  last_name: string;
  hourly_rate: string;
  employee_number: string;
  /** The chosen employee without a login (mode "existing"). */
  employee_id: number | null;
};

export const EMPTY_USER_FORM: UserFormValues = {
  mode: 'new',
  email: '',
  role: 'worker',
  first_name: '',
  last_name: '',
  hourly_rate: '',
  employee_number: '',
  employee_id: null,
};

export type UserFormErrors = Partial<Record<keyof UserFormValues, string>>;

const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
const RATE = /^\d{1,6}(\.\d{1,4})?$/;

/** Checks the form before anything is sent; the server still decides. Returns the request body. */
export function validateUserForm(values: UserFormValues): {
  errors: UserFormErrors;
  input: InviteInput | null;
} {
  const errors: UserFormErrors = {};
  const email = values.email.trim();
  if (!email) errors.email = 'Enter an email address.';
  else if (!EMAIL.test(email)) errors.email = 'Enter a valid email address.';

  if (values.mode === 'existing') {
    if (values.employee_id === null) errors.employee_id = 'Choose an employee.';
    if (Object.keys(errors).length) return { errors, input: null };
    return {
      errors,
      input: { email, role: values.role, employee_id: values.employee_id! },
    };
  }

  if (!values.first_name.trim()) errors.first_name = 'Enter a first name.';
  if (!values.last_name.trim()) errors.last_name = 'Enter a last name.';
  const rate = values.hourly_rate.trim();
  if (!rate) errors.hourly_rate = 'Enter an hourly rate.';
  else if (!RATE.test(rate)) errors.hourly_rate = 'Enter the rate as a number, like 24.50.';
  const number = values.employee_number.trim();
  if (number.length > 32)
    errors.employee_number = 'The employee number can be at most 32 characters.';
  if (Object.keys(errors).length) return { errors, input: null };
  return {
    errors,
    input: {
      email,
      role: values.role,
      first_name: values.first_name.trim(),
      last_name: values.last_name.trim(),
      hourly_rate: rate,
      ...(number ? { employee_number: number } : {}),
    },
  };
}
