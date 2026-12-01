import { ApiError } from '@/api/errors';

import {
  EMPTY_CLIENT_FORM,
  EMPTY_CLIENT_MANAGER_FORM,
  nameTaken,
  validateClientForm,
  validateClientManagerForm,
} from './client-form';
import { clientDetailSchema, clientManagerSaveSchema } from './schemas';

describe('validateClientForm', () => {
  it('requires a name and trims it', () => {
    expect(validateClientForm({ ...EMPTY_CLIENT_FORM, name: '  ' }).errors.name).toBe(
      'Enter a name.',
    );
    expect(validateClientForm({ ...EMPTY_CLIENT_FORM, name: ' Acme ' }).input).toEqual({
      name: 'Acme',
      uses_client_managers: false,
      is_active: true,
    });
  });

  it('sends only changed fields when editing', () => {
    const initial = { name: 'Acme', uses_client_managers: false, is_active: true };
    expect(validateClientForm({ ...initial }, initial).input).toEqual({});
    expect(validateClientForm({ ...initial, is_active: false }, initial).input).toEqual({
      is_active: false,
    });
  });
});

describe('validateClientManagerForm', () => {
  it('requires a name, checks email and phone, and keeps inner spaces', () => {
    const { errors } = validateClientManagerForm({
      ...EMPTY_CLIENT_MANAGER_FORM,
      name: '\t',
      email: 'nope',
      phone: '1'.repeat(41),
    });
    expect(Object.keys(errors).sort()).toEqual(['email', 'name', 'phone']);
    expect(
      validateClientManagerForm({ ...EMPTY_CLIENT_MANAGER_FORM, name: ' Jane  Smith ' }).input,
    ).toEqual({ name: 'Jane  Smith', email: '', phone: '' });
  });

  it('sends an emptied email or phone as "" when editing, which clears it', () => {
    const initial = { name: 'Jane', email: 'j@x.example', phone: '555', is_active: true };
    expect(validateClientManagerForm({ ...initial, email: ' ' }, initial).input).toEqual({
      email: '',
    });
    expect(validateClientManagerForm({ ...initial }, initial).input).toEqual({});
    expect(
      validateClientManagerForm({ ...initial, is_active: false, phone: '' }, initial).input,
    ).toEqual({ phone: '', is_active: false });
  });
});

describe('nameTaken', () => {
  it('reads the existing record from a 409 client_manager_name_taken', () => {
    const error = new ApiError(409, 'client_manager_name_taken', 'Taken.', {
      client_manager_id: 8,
      is_active: false,
    });
    expect(nameTaken(error)).toEqual({ clientManagerId: 8, isActive: false });
    expect(nameTaken(new ApiError(409, 'conflict', 'x'))).toBeNull();
    expect(nameTaken(new Error('x'))).toBeNull();
  });
});

describe('schemas', () => {
  const manager = {
    id: 8,
    client_id: 3,
    name: 'Jane',
    is_active: true,
    created_at: '2026-12-02T09:00:00-05:00',
    updated_at: '2026-12-02T09:00:00-05:00',
  };

  it('accept Client Managers with or without contact details', () => {
    const detail = clientDetailSchema.parse({
      id: 3,
      name: 'Acme',
      is_active: true,
      uses_client_managers: true,
      active_client_manager_count: 1,
      created_at: manager.created_at,
      updated_at: manager.updated_at,
      client_managers: [manager, { ...manager, id: 9, email: 'a@b.example', phone: '' }],
    });
    expect(detail.client_managers[0]!.email).toBeUndefined();
    expect(detail.client_managers[1]!.email).toBe('a@b.example');
    expect(clientManagerSaveSchema.parse({ ...manager, reactivated: true }).reactivated).toBe(true);
  });
});
