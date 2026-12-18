import type { ReactNode } from 'react';

import { Banner, Screen } from '@/components/ui';
import { Capability, useCan } from '@/features/auth/capabilities';

/**
 * Invoicing screens are for `invoicing.view` (Managers and Admins). The routes exist only in those
 * role groups; the API enforces the permission, and Admin-only actions check `invoicing.manage`.
 */
export function InvoicingGate({ children }: { children: ReactNode }) {
  const can = useCan();
  if (!can(Capability.invoicingView)) {
    return (
      <Screen>
        <Banner tone="danger">Only Managers and Admins can see invoicing.</Banner>
      </Screen>
    );
  }
  return <>{children}</>;
}
