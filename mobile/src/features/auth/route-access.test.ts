/**
 * Route groups are the first line of UX protection: a role group only
 * contains the screens that role may use (decision M2). The API enforces the
 * actual permissions.
 */
import { dashboardItems } from '@/features/dashboard/menu';
import { makeUser } from '@/test-utils/fixtures';

// eslint-disable-next-line @typescript-eslint/no-require-imports
const fs = require('node:fs') as {
  readdirSync: (path: string, options: { recursive: true }) => string[];
};

const GROUPS = ['worker', 'leadhand', 'manager', 'admin'] as const;
const PAYROLL_ROUTES = ['payroll/index.tsx', 'payroll/preview.tsx', 'payroll/runs/[id].tsx'];
const INVOICING_ROUTES = [
  'invoicing/index.tsx',
  'invoicing/invoices/[id].tsx',
  'invoicing/periods/[start].tsx',
];

function routes(group: string): string[] {
  return fs
    .readdirSync(`${process.cwd()}/app/(${group})/${group}`, { recursive: true })
    .map((file) => file.replace(/\\/g, '/'))
    .filter((file) => file.endsWith('.tsx') && !file.endsWith('_layout.tsx'))
    .sort();
}

it('gives Employees their dashboard, time, jobs (and job creation), history and account', () => {
  expect(routes('worker')).toEqual([
    'account.tsx',
    'history/[id].tsx',
    'history/client-manager.tsx',
    'history/correct.tsx',
    'history/index.tsx',
    'history/lunch.tsx',
    'index.tsx',
    'jobs/[id]/index.tsx',
    'jobs/[id]/notes.tsx',
    'jobs/index.tsx',
    'jobs/new.tsx',
    'time.tsx',
  ]);
});

it('gives LeadHands crew screens and Team, but not LeadHand designation, reports or invoicing', () => {
  const leadhand = routes('leadhand');
  expect(leadhand).toEqual(
    expect.arrayContaining([
      'jobs/[id]/crew.tsx',
      'jobs/[id]/assignments.tsx',
      'jobs/[id]/edit.tsx',
      'jobs/[id]/client.tsx',
      'jobs/[id]/notes.tsx',
      'jobs/[id]/client-history.tsx',
      'jobs/new.tsx',
      'attendance/index.tsx',
      'attendance/[id].tsx',
      'team.tsx',
    ]),
  );
  for (const route of [
    'jobs/[id]/lead-hand.tsx',
    'jobs/classify.tsx',
    'reports.tsx',
    ...INVOICING_ROUTES,
    ...PAYROLL_ROUTES,
  ]) {
    expect(leadhand).not.toContain(route);
  }
});

const CORRECTION_ROUTES = [
  'attendance/client-manager.tsx',
  'attendance/correct.tsx',
  'attendance/lunch.tsx',
  'attendance/corrections/[id].tsx',
  'attendance/corrections/index.tsx',
];

const CLIENT_ROUTES = [
  'clients/[id]/edit.tsx',
  'clients/[id]/index.tsx',
  'clients/[id]/managers/[managerId].tsx',
  'clients/[id]/managers/new.tsx',
  'clients/index.tsx',
  'clients/new.tsx',
];

it.each(['manager', 'admin'])('gives %s every management screen', (group) => {
  expect(routes(group)).toEqual(
    [
      ...routes('leadhand'),
      'jobs/classify.tsx',
      'jobs/[id]/lead-hand.tsx',
      'reports.tsx',
      ...INVOICING_ROUTES,
      ...CLIENT_ROUTES,
      ...PAYROLL_ROUTES,
      ...CORRECTION_ROUTES,
      // User management is Admins only (ADR 016).
      ...(group === 'admin' ? ['users/new.tsx'] : []),
    ].sort(),
  );
});

it.each(['worker', 'leadhand', 'manager'])(
  'gives %s no user-management screens (ADR 016)',
  (group) => {
    expect(routes(group).filter((route) => route.startsWith('users/'))).toEqual([]);
  },
);

it.each(['worker', 'leadhand'])('gives %s no client screens (ADR 012)', (group) => {
  expect(routes(group).filter((route) => route.startsWith('clients/'))).toEqual([]);
});

it.each(GROUPS)('only offers %s dashboard items that exist in its route group', (group) => {
  const files = routes(group);
  for (const item of dashboardItems(makeUser(group))) {
    const path = item.path.replace(/^\//, '');
    expect([`${path}.tsx`, `${path}/index.tsx`].some((file) => files.includes(file))).toBe(true);
  }
});

it.each(['worker', 'leadhand'] as const)(
  'gives %s no payroll screens and no payroll menu entry',
  (group) => {
    expect(routes(group).filter((route) => route.startsWith('payroll'))).toEqual([]);
    expect(dashboardItems(makeUser(group)).map((i) => i.key)).not.toContain('payroll');
  },
);

it.each(['manager', 'admin'] as const)('shows %s the payroll entry, as a real screen', (group) => {
  const payroll = dashboardItems(makeUser(group)).find((i) => i.key === 'payroll');
  expect(payroll).toMatchObject({ path: '/payroll' });
  expect(payroll?.comingSoon).toBeUndefined();
});

it.each(['worker', 'leadhand'] as const)(
  'gives %s the request screen but no correction decisions (ADR 013)',
  (group) => {
    expect(routes(group)).toContain('history/correct.tsx');
    expect(routes(group)).toContain('history/lunch.tsx');
    expect(routes(group)).toContain('history/client-manager.tsx');
    expect(
      routes(group).filter((route) => /^attendance\/(correct|lunch|client-manager)/.test(route)),
    ).toEqual([]);
  },
);
