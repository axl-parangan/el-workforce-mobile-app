import type { ReactNode } from 'react';

import { Banner, Screen } from '@/components/ui';
import { Capability, useCan } from '@/features/auth/capabilities';

/**
 * Payroll screens are for `payroll.manage` (Managers and Admins). The routes
 * exist only in those role groups; the API enforces the permission.
 */
export function PayrollGate({ children }: { children: ReactNode }) {
  const can = useCan();
  if (!can(Capability.payrollManage)) {
    return (
      <Screen>
        <Banner tone="danger">Only Managers and Admins can manage payroll.</Banner>
      </Screen>
    );
  }
  return <>{children}</>;
}
