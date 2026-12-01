import type { ReactNode } from 'react';

import { Banner, Screen } from '@/components/ui';
import { Capability, useCan } from '@/features/auth/capabilities';

/**
 * Client screens are for `clients.manage` (Managers and Admins). The routes
 * exist only in those role groups; the API enforces the permission.
 */
export function ClientsGate({ children }: { children: ReactNode }) {
  const can = useCan();
  if (!can(Capability.clientsManage)) {
    return (
      <Screen>
        <Banner tone="danger">Only Managers and Admins can manage clients.</Banner>
      </Screen>
    );
  }
  return <>{children}</>;
}
