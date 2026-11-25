/**
 * Display terminology (WorkForce / Crew Leader). These tests protect two things:
 * the wording users read, and the internal identifiers the app must keep.
 */
import { messageForCode } from '@/api/error-messages';
import { ROLE_LABELS, roleSchema, KNOWN_ROLES } from '@/features/auth/schemas';
import { rolePath } from '@/features/auth/capabilities';
import { dashboardItems } from '@/features/dashboard/menu';
import { makeUser } from '@/test-utils/fixtures';

import { countOf, TERMS } from './labels';

describe('display terms', () => {
  it('shows the stored worker role as WorkForce and leadhand as Crew Leader', () => {
    expect(ROLE_LABELS.worker).toBe('WorkForce');
    expect(ROLE_LABELS.leadhand).toBe('Crew Leader');
    expect(ROLE_LABELS.admin).toBe('Admin');
    expect(ROLE_LABELS.manager).toBe('Manager');
  });

  it('gives natural plurals and counted phrases', () => {
    expect(TERMS.crewLeaderPlural).toBe('Crew Leaders');
    expect(TERMS.workforcePlural).toBe('WorkForce members');
    expect(countOf(1, 'WorkForce member', 'WorkForce members')).toBe('1 WorkForce member');
    expect(countOf(3, 'WorkForce member', 'WorkForce members')).toBe('3 WorkForce members');
    expect(countOf(0, 'person', 'people')).toBe('0 people');
    expect(countOf(1, 'person', 'people')).toBe('1 person');
  });
});

describe('internal identifiers are unchanged', () => {
  it('keeps the stored role values, which the API and stores still use', () => {
    expect(KNOWN_ROLES).toEqual(['admin', 'manager', 'leadhand', 'worker']);
    expect(roleSchema.parse('worker')).toBe('worker');
    expect(roleSchema.parse('leadhand')).toBe('leadhand');
    expect(roleSchema.parse('contractor')).toBe('unknown');
  });

  it('keeps the role route groups', () => {
    expect(rolePath('worker', '/time')).toBe('/worker/time');
    expect(rolePath('leadhand', '/team')).toBe('/leadhand/team');
  });

  it('keeps the capability-driven dashboard for each role, unchanged', () => {
    const keys = (role: 'worker' | 'leadhand') => dashboardItems(makeUser(role)).map((i) => i.key);
    expect(keys('worker')).toEqual(['time', 'jobs', 'payroll', 'account']);
    expect(keys('leadhand')).toEqual(['time', 'jobs', 'payroll', 'team', 'attendance', 'account']);
  });
});

describe('dashboard copy uses the display terms', () => {
  it('labels the account badge with the display role, never the stored value', () => {
    expect(ROLE_LABELS[roleSchema.parse('worker')]).toBe('WorkForce');
    expect(ROLE_LABELS[roleSchema.parse('leadhand')]).toBe('Crew Leader');
  });
});

describe('user-facing messages use the display terms', () => {
  it('translates backend error codes for display only', () => {
    expect(messageForCode('not_eligible_lead_hand')).toBe(
      'Only an active Crew Leader can lead a job.',
    );
    // The code itself is the backend's identifier and is not changed.
    expect(messageForCode('not_eligible_lead_hand')).not.toMatch(/not_eligible/);
  });
});
