import { makeJob, makeUser } from '@/test-utils/fixtures';

import { jobPermissions } from './permissions';
import type { JobStatus } from './schemas';

const managed = makeJob({}, { manages_job: true, is_lead_hand: true });
const notManaged = makeJob({}, { manages_job: false });

it('gives Employees no crew, assignment or editing actions', () => {
  const allowed = jobPermissions(makeUser('worker'), managed);
  expect(Object.values(allowed).some(Boolean)).toBe(false);
});

it('gives LeadHands crew actions only on jobs they manage', () => {
  const lead = makeUser('leadhand');
  expect(jobPermissions(lead, managed)).toEqual({
    canEdit: true,
    editsAllFields: false,
    canRecordCrew: true,
    crewPunchesOnlineOnly: false,
    canViewAssignments: true,
    canManageAssignments: false,
    canDesignateLeadHand: false,
    canSelfAssign: false, // already assigned
    canViewAttendance: true,
    canChangeClient: true, // a client job they lead
    canChangeKind: false,
    canClearClient: false,
    canViewClientHistory: true,
  });
  const elsewhere = jobPermissions(lead, notManaged);
  expect(elsewhere.canEdit || elsewhere.canRecordCrew || elsewhere.canViewAssignments).toBe(false);
  expect(elsewhere.canViewAttendance).toBe(false);
});

it.each(['manager', 'admin'] as const)('gives %s company-wide management', (role) => {
  expect(jobPermissions(makeUser(role), notManaged)).toEqual({
    canEdit: true,
    editsAllFields: true,
    canRecordCrew: true,
    crewPunchesOnlineOnly: true,
    canViewAssignments: true,
    canManageAssignments: true,
    canDesignateLeadHand: true,
    canSelfAssign: false, // Managers and Admins use assignment management instead
    canViewAttendance: true,
    canChangeClient: true,
    canChangeKind: true,
    canClearClient: true,
    canViewClientHistory: true,
  });
});

describe('self-assignment (LeadHands only)', () => {
  const unassigned = (status: JobStatus) =>
    makeJob({ status }, { manages_job: false, my_assignment_id: null });

  it('is offered on assignable jobs the LeadHand is not assigned to', () => {
    const lead = makeUser('leadhand');
    for (const status of ['planned', 'active', 'on_hold'] as const) {
      expect(jobPermissions(lead, unassigned(status)).canSelfAssign).toBe(true);
    }
    for (const status of ['completed', 'cancelled'] as const) {
      expect(jobPermissions(lead, unassigned(status)).canSelfAssign).toBe(false);
    }
  });

  it('grants no management of the joined job', () => {
    const joined = makeJob({}, { manages_job: false, my_assignment_id: 55 });
    expect(jobPermissions(makeUser('leadhand'), joined)).toMatchObject({
      canSelfAssign: false,
      canEdit: false,
      canRecordCrew: false,
      canViewAssignments: false,
      canViewAttendance: false,
    });
  });

  it('is never offered to Employees', () => {
    expect(jobPermissions(makeUser('worker'), unassigned('active')).canSelfAssign).toBe(false);
  });
});

describe('changing a job’s client (ADR 012, Phase 2)', () => {
  const internal = makeJob({ kind: 'internal' }, { manages_job: true });

  it('gives Employees nothing', () => {
    const allowed = jobPermissions(makeUser('worker'), managed);
    expect([
      allowed.canChangeClient,
      allowed.canChangeKind,
      allowed.canClearClient,
      allowed.canViewClientHistory,
    ]).toEqual([false, false, false, false]);
  });

  it('lets a Crew Leader change the client only of a client job they lead', () => {
    const lead = makeUser('leadhand');
    expect(jobPermissions(lead, managed).canChangeClient).toBe(true);
    expect(jobPermissions(lead, notManaged).canChangeClient).toBe(false);
    expect(jobPermissions(lead, internal).canChangeClient).toBe(false);
    expect(jobPermissions(lead, notManaged).canViewClientHistory).toBe(false);
    expect(jobPermissions(lead, internal).canViewClientHistory).toBe(true);
  });

  it('never lets a Crew Leader clear a client or change the kind', () => {
    const allowed = jobPermissions(makeUser('leadhand'), managed);
    expect([allowed.canClearClient, allowed.canChangeKind]).toEqual([false, false]);
  });

  it.each(['manager', 'admin'] as const)(
    'lets %s change any job, including an internal one',
    (role) => {
      expect(jobPermissions(makeUser(role), internal).canChangeClient).toBe(true);
      expect(jobPermissions(makeUser(role), notManaged).canChangeKind).toBe(true);
    },
  );
});
