import { useQuery } from '@tanstack/react-query';

import { getClient, listClients } from './api';

export const clientKeys = {
  all: ['clients'] as const,
  list: (params: object) => ['clients', 'list', params] as const,
  detail: (id: number) => ['clients', 'detail', id] as const,
};

/** Client search (Managers and Admins). Online only. */
export function useClientList(params: { search?: string; is_active?: boolean }) {
  return useQuery({
    queryKey: clientKeys.list(params),
    queryFn: () => listClients({ ...params, page_size: 100 }),
  });
}

/** A client with all its Client Managers (active and inactive). Online only. */
export function useClient(id: number) {
  return useQuery({
    queryKey: clientKeys.detail(id),
    queryFn: () => getClient(id),
    enabled: Number.isInteger(id),
  });
}
