import { useQuery } from '@tanstack/react-query';

import { getPreview, getRun, listPeriods } from './api';

export const payrollKeys = {
  all: ['payroll'] as const,
  periods: (around?: string) => ['payroll', 'periods', around ?? null] as const,
  preview: (periodStart: string) => ['payroll', 'preview', periodStart] as const,
  run: (id: number) => ['payroll', 'run', id] as const,
};

/** Online only: payroll data is never cached on the device. */
export function usePeriods(around?: string) {
  return useQuery({ queryKey: payrollKeys.periods(around), queryFn: () => listPeriods(around) });
}

export function usePreview(periodStart: string) {
  return useQuery({
    queryKey: payrollKeys.preview(periodStart),
    queryFn: () => getPreview(periodStart),
    enabled: Boolean(periodStart),
  });
}

export function useRun(id: number) {
  return useQuery({
    queryKey: payrollKeys.run(id),
    queryFn: () => getRun(id),
    enabled: Number.isInteger(id),
  });
}
