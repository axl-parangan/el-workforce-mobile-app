import type { IconName } from '@/components/icon';
import { Capability, can } from '@/features/auth/capabilities';
import type { CurrentUser } from '@/features/auth/schemas';

export const ADMIN_SETTINGS_LABEL = 'Admin settings';

export type DashboardItem = {
  key: string;
  label: string;
  icon: IconName;
  /** Path inside the user's role group, e.g. `/time`. */
  path: string;
  /** No backend yet: the screen is an honest placeholder. */
  comingSoon?: boolean;
};

/**
 * Dashboard entries, chosen only from the capabilities the server issued in
 * `/auth/me/`. This is a presentation map onto existing capabilities, not a
 * permission system: every screen and API still enforces its own access.
 */
const ITEMS: (DashboardItem & { visible: (user: CurrentUser) => boolean })[] = [
  {
    key: 'time',
    label: 'Time Log',
    icon: 'clock',
    path: '/time',
    visible: (u) => can(u, Capability.attendanceRecordSelf),
  },
  {
    key: 'jobs',
    label: 'Jobs',
    icon: 'briefcase',
    path: '/jobs',
    visible: (u) => can(u, Capability.jobsViewAssigned, Capability.jobsViewAny),
  },
  {
    // Payroll runs (Managers and Admins, payroll.manage). Employees have no
    // pay view yet; the entry is hidden from anyone without the capability.
    key: 'payroll',
    label: 'Payroll',
    icon: 'dollar',
    path: '/payroll',
    visible: (u) => can(u, Capability.payrollManage),
  },
  {
    // Invoices (ADR 015): Managers view, Admins manage. Hours only.
    key: 'invoicing',
    label: 'Invoicing',
    icon: 'invoice',
    path: '/invoicing',
    visible: (u) => can(u, Capability.invoicingView),
  },
  {
    // Reports are company-wide: shown with company-wide attendance access.
    key: 'reports',
    label: 'Reports',
    icon: 'chart',
    path: '/reports',
    visible: (u) => can(u, Capability.attendanceViewAny),
  },
  {
    // Managers/Admins: company directory. LeadHands: the crews of jobs they manage.
    key: 'team',
    label: 'Team',
    icon: 'team',
    path: '/team',
    visible: (u) => can(u, Capability.employeesViewAny, Capability.attendanceViewCrew),
  },
  {
    // Client master data (ADR 012): Managers and Admins only. Crew Leaders'
    // `clients.view` has no screen yet; Employees never browse clients.
    key: 'clients',
    label: 'Clients',
    icon: 'building',
    path: '/clients',
    visible: (u) => can(u, Capability.clientsManage),
  },
  {
    key: 'attendance',
    label: 'Attendance',
    icon: 'attendance',
    path: '/attendance',
    visible: (u) => can(u, Capability.attendanceViewAny, Capability.attendanceViewCrew),
  },
  { key: 'account', label: 'My Account', icon: 'user', path: '/account', visible: () => true },
];

export function dashboardItems(user: CurrentUser | null): DashboardItem[] {
  if (!user) return [];
  return ITEMS.filter((item) => item.visible(user)).map(({ visible: _visible, ...item }) => ({
    ...item,
    // Admins manage users here (ADR 016); everyone else keeps "My Account".
    label:
      item.key === 'account' && can(user, Capability.accountsManageStaff)
        ? ADMIN_SETTINGS_LABEL
        : item.label,
  }));
}
