import { useQuery } from '@tanstack/react-query';

import { listEmployeesWithoutLogin, listUsers } from './api';

export const userKeys = {
  all: ['users'] as const,
  list: (params: object) => ['users', 'list', params] as const,
  employees: (params: object) => ['users', 'employees-without-login', params] as const,
};

/** The Admin user list (online only). */
export function useUserList(params: { search?: string }) {
  return useQuery({
    queryKey: userKeys.list(params),
    queryFn: () => listUsers({ ...params, page_size: 100 }),
  });
}

export function useEmployeesWithoutLogin(params: { search?: string }) {
  return useQuery({
    queryKey: userKeys.employees(params),
    queryFn: () => listEmployeesWithoutLogin({ ...params, page_size: 100 }),
  });
}
