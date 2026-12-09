import { useQuery } from '@tanstack/react-query';

import { getStaffCorrection, listStaffCorrections } from './api';

export const correctionKeys = {
  all: ['corrections'] as const,
  staffList: ['corrections', 'staff', 'list'] as const,
  staff: (id: number) => ['corrections', 'staff', id] as const,
};

/** Online only; pending requests first (the API sorts newest first). */
export function useStaffCorrections(enabled = true) {
  return useQuery({
    queryKey: correctionKeys.staffList,
    queryFn: async () => {
      const page = await listStaffCorrections();
      const results = [...page.results].sort(
        (a, b) => Number(b.status === 'pending') - Number(a.status === 'pending'),
      );
      return { ...page, results };
    },
    enabled,
  });
}

export function useStaffCorrection(id: number) {
  return useQuery({
    queryKey: correctionKeys.staff(id),
    queryFn: () => getStaffCorrection(id),
    enabled: Number.isInteger(id),
  });
}
