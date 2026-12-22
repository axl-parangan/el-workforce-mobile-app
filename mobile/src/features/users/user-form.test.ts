import { EMPTY_USER_FORM, ROLE_CHOICES, validateUserForm, type UserFormValues } from './user-form';

const person: UserFormValues = {
  ...EMPTY_USER_FORM,
  email: ' Nova@Example.com ',
  first_name: ' Nova ',
  last_name: 'Crew',
  hourly_rate: '24.50',
};

it('offers Manager, Crew Leader and Worker, never Admin', () => {
  expect(ROLE_CHOICES.map((r) => r.label)).toEqual(['Manager', 'Crew Leader', 'Worker']);
});

it.each(['manager', 'leadhand', 'worker'] as const)('builds the body for a new %s', (role) => {
  const { errors, input } = validateUserForm({ ...person, role, employee_number: ' E-7 ' });
  expect(errors).toEqual({});
  expect(input).toEqual({
    email: 'Nova@Example.com',
    role,
    first_name: 'Nova',
    last_name: 'Crew',
    hourly_rate: '24.50',
    employee_number: 'E-7',
  });
});

it('leaves the employee number out when blank', () => {
  expect(validateUserForm(person).input).not.toHaveProperty('employee_number');
});

it('checks every required field of a new person', () => {
  const { errors, input } = validateUserForm({ ...EMPTY_USER_FORM });
  expect(input).toBeNull();
  expect(Object.keys(errors).sort()).toEqual(['email', 'first_name', 'hourly_rate', 'last_name']);
});

it.each(['abc', '12.12345', '-5', '1,5', ''])('refuses the hourly rate %p', (hourly_rate) => {
  expect(validateUserForm({ ...person, hourly_rate }).errors.hourly_rate).toBeTruthy();
});

it.each(['0', '24', '24.5', '24.5000'])('accepts the hourly rate %p', (hourly_rate) => {
  expect(validateUserForm({ ...person, hourly_rate }).errors.hourly_rate).toBeUndefined();
});

it.each(['nope', 'a@b', 'a b@c.com', ''])('refuses the email %p', (email) => {
  expect(validateUserForm({ ...person, email }).errors.email).toBeTruthy();
});

it('refuses an employee number over 32 characters', () => {
  expect(
    validateUserForm({ ...person, employee_number: 'x'.repeat(33) }).errors.employee_number,
  ).toBeTruthy();
});

it('needs a chosen employee for an existing one, and sends no pay fields', () => {
  const existing: UserFormValues = {
    ...EMPTY_USER_FORM,
    mode: 'existing',
    email: 'f@example.com',
    role: 'leadhand',
  };
  expect(validateUserForm(existing).errors.employee_id).toBe('Choose an employee.');
  const { input } = validateUserForm({ ...existing, employee_id: 31, hourly_rate: '99' });
  expect(input).toEqual({ email: 'f@example.com', role: 'leadhand', employee_id: 31 });
});
