import { useQuery } from '@tanstack/react-query';

import { getInvoice, getPeriod, listPeriods } from './api';

export const invoicingKeys = {
  all: ['invoicing'] as const,
  periods: (around?: string) => ['invoicing', 'periods', around ?? null] as const,
  period: (start: string) => ['invoicing', 'period', start] as const,
  invoice: (id: number) => ['invoicing', 'invoice', id] as const,
};

/** Online only: invoicing data is never cached on the device. */
export function usePeriods(around?: string) {
  return useQuery({ queryKey: invoicingKeys.periods(around), queryFn: () => listPeriods(around) });
}

export function usePeriodBilling(start: string) {
  return useQuery({
    queryKey: invoicingKeys.period(start),
    queryFn: () => getPeriod(start),
    enabled: Boolean(start),
  });
}

export function useInvoice(id: number) {
  return useQuery({
    queryKey: invoicingKeys.invoice(id),
    queryFn: () => getInvoice(id),
    enabled: Number.isInteger(id),
  });
}
