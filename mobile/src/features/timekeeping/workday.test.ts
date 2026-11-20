/**
 * Finishing the workday through the real outbox (SQLite), punch service and
 * sync runner, against the fake server's workday rules.
 */
import { runMigrations } from '@/offline/migrations';
import {
  enqueuePendingEvents,
  getEventCounts,
  listPendingEvents,
  markEventForRetry,
  markEventRejected,
  markEventsSyncing,
  markEventSynced,
  releaseEvents,
  type PendingEvent,
} from '@/offline/queue/pending-events';
import { runSync } from '@/offline/sync/sync-runner';
import { createFakeServer, type FakeServer } from '@/test-utils/fake-timekeeping-server';
import { openTestDatabase, type TestDatabase } from '@/test-utils/node-sqlite';

import { deriveAttendance } from './attendance-state';
import { finishLunchFor, punchPayloadSchema, toSyncEvent, type PunchPayload } from './punch-events';
import { recordPunches, type PunchDeps } from './punch-service';

let db: TestDatabase;
let server: FakeServer;
let owner: number | null;
let counter = 0;

beforeEach(async () => {
  db = openTestDatabase();
  await runMigrations(db);
  server = createFakeServer();
  owner = 1;
});
afterEach(() => db.close());

function punch(
  action: PunchPayload['action_type'],
  at: string,
  extra: Partial<PunchPayload> = {},
): PunchPayload {
  counter += 1;
  return {
    event_id: `00000000-0000-4000-8000-${String(counter).padStart(12, '0')}`,
    action_type: action,
    job_id: 1,
    captured_at: at,
    location: null,
    ...extra,
  };
}

const finish = (lunch: 'paid' | 'unpaid') => ({ finish_workday: { lunch } });

async function queue(userId: number, ...payloads: PunchPayload[]) {
  await enqueuePendingEvents(
    db,
    userId,
    payloads.map((payload) => ({ type: 'punch', id: payload.event_id, payload })),
  );
}

function syncNow() {
  return runSync({
    getOwner: () => owner,
    listPending: (userId, limit) => listPendingEvents(db, userId, limit),
    markSyncing: (ids) => markEventsSyncing(db, ids),
    markSynced: (id, outcome) => markEventSynced(db, id, outcome),
    markRejected: (id, error, outcome) => markEventRejected(db, id, error, outcome),
    markRetry: (id, error) => markEventForRetry(db, id, error),
    upload: (events) => server.sync(owner, events),
  });
}

function punchDeps(): PunchDeps {
  return {
    countUnsynced: async (userId) => (await getEventCounts(db, userId)).unsynced,
    enqueue: (userId, events, status) => enqueuePendingEvents(db, userId, events, { status }),
    submit: (payload) => server.submit(owner!, payload),
    markSynced: (id, outcome) => markEventSynced(db, id, outcome),
    markRejected: (id, error, outcome) => markEventRejected(db, id, error, outcome),
    markRetry: (id, error) => markEventForRetry(db, id, error),
    release: (ids) => releaseEvents(db, ids),
    requestSync: () => undefined,
  };
}

describe('payload', () => {
  it('sends finish_workday only when finishing, and old queued payloads still parse', () => {
    const final = punch('clock_out', '2026-03-10T17:00:00-04:00', finish('paid'));
    expect(toSyncEvent(final)).toMatchObject({ finish_workday: { lunch: 'paid' } });
    const plain = punch('clock_out', '2026-03-10T11:00:00-04:00');
    expect(toSyncEvent(plain)).not.toHaveProperty('finish_workday');
    // A punch queued by an earlier app version has no such field.
    expect(punchPayloadSchema.safeParse({ ...plain }).success).toBe(true);
    // Never defaulted: an empty finish is invalid.
    expect(punchPayloadSchema.safeParse({ ...plain, finish_workday: {} }).success).toBe(false);
  });

  it('reads one lunch per employee for group punches', () => {
    const group = punch('clock_out', '2026-03-10T17:00:00-04:00', {
      employee_ids: [30, 40],
      finish_workday: {
        employees: [
          { employee_id: 30, lunch: 'paid' },
          { employee_id: 40, lunch: 'unpaid' },
        ],
      },
    });
    expect(finishLunchFor(group, 30)).toBe('paid');
    expect(finishLunchFor(group, 40)).toBe('unpaid');
    expect(finishLunchFor(group, 50)).toBeNull();
    expect(
      finishLunchFor(punch('clock_out', '2026-03-10T17:00:00-04:00', finish('unpaid')), null),
    ).toBe('unpaid');
  });
});

describe('offline final clock-out', () => {
  it('syncs a multi-job offline day once, with one closure, and repeated syncs change nothing', async () => {
    await queue(1, punch('clock_in', '2026-03-10T08:00:00-04:00', { job_id: 1 }));
    await queue(
      1,
      punch('clock_out', '2026-03-10T11:00:00-04:00', { job_id: 1 }),
      punch('clock_in', '2026-03-10T11:00:00-04:00', { job_id: 2 }),
    );
    const final = punch('clock_out', '2026-03-10T17:00:00-04:00', { job_id: 2, ...finish('paid') });
    await queue(1, final);

    expect(await syncNow()).toMatchObject({ synced: 4, rejected: 0 });
    await db.runAsync(`UPDATE pending_events SET status = 'pending'`); // as if responses were lost
    expect(await syncNow()).toMatchObject({ synced: 4, rejected: 0 });

    expect(server.sessions).toHaveLength(2);
    expect([...server.closures.entries()]).toEqual([
      ['10|2026-03-10', { lunch: 'paid', at: final.captured_at, eventId: final.event_id }],
    ]);
    expect(server.requests.every((r) => r.eventIds.includes(final.event_id))).toBe(true);
  });

  it('refuses a clock-in queued after the finish', async () => {
    await queue(1, punch('clock_in', '2026-03-10T08:00:00-04:00'));
    await queue(1, punch('clock_out', '2026-03-10T12:00:00-04:00', finish('unpaid')));
    await queue(1, punch('clock_in', '2026-03-10T13:00:00-04:00'));

    expect(await syncNow()).toMatchObject({ synced: 2, rejected: 1 });
    const [rejected] = await db.getAllAsync<{ outcome: string }>(
      `SELECT outcome FROM pending_events WHERE status = 'rejected'`,
    );
    expect(JSON.parse(rejected!.outcome)).toMatchObject({ code: 'workday_finished' });
  });

  it('keeps a pending final clock-out with its account across a sign-out', async () => {
    const final = punch('clock_out', '2026-03-10T17:00:00-04:00', finish('paid'));
    await queue(1, punch('clock_in', '2026-03-10T08:00:00-04:00'), final);

    owner = 2; // another employee signs in on the same phone
    await syncNow();
    expect(server.requests.flatMap((r) => r.eventIds)).not.toContain(final.event_id);
    expect(await getEventCounts(db, 2)).toMatchObject({ otherAccounts: 2 });

    owner = 1;
    expect(await syncNow()).toMatchObject({ synced: 2 });
    expect(server.closures.size).toBe(1);
  });

  it('online first: a lost response is retried under the same event id, never twice', async () => {
    await recordPunches(punchDeps(), 1, [punch('clock_in', '2026-03-10T08:00:00-04:00')]);
    server.dropNextResponse();
    const final = punch('clock_out', '2026-03-10T17:00:00-04:00', finish('paid'));

    const [outcome] = await recordPunches(punchDeps(), 1, [final]);
    expect(outcome).toMatchObject({ kind: 'queued' });
    expect(await syncNow()).toMatchObject({ synced: 1 });

    expect(server.closures.size).toBe(1);
    const stored = (await listPendingEvents(db, 1)).length;
    expect(stored).toBe(0);
  });
});

describe('derived attendance', () => {
  const today = '2026-03-10';

  function pending(payload: PunchPayload, overrides: Partial<PendingEvent> = {}): PendingEvent {
    counter += 1;
    return {
      id: payload.event_id,
      type: 'punch',
      payload,
      status: 'pending',
      attempts: 0,
      lastError: null,
      outcome: null,
      userId: 1,
      sequence: counter,
      createdAt: payload.captured_at,
      updatedAt: payload.captured_at,
      ...overrides,
    };
  }

  it('shows a queued finish as provisional, and a job-switch clock-out never as finished', () => {
    const base = { status: null, statusFetchedAt: null, employeeId: 10, today };
    const finished = deriveAttendance({
      ...base,
      events: [
        pending(punch('clock_in', '2026-03-10T08:00:00-04:00')),
        pending(punch('clock_out', '2026-03-10T17:00:00-04:00', finish('unpaid'))),
      ],
    });
    expect(finished.open).toBeNull();
    expect(finished.finished).toEqual({
      workDate: today,
      lunch: 'unpaid',
      at: '2026-03-10T17:00:00-04:00',
      provisional: true,
    });

    const switched = deriveAttendance({
      ...base,
      events: [
        pending(punch('clock_in', '2026-03-10T08:00:00-04:00')),
        pending(punch('clock_out', '2026-03-10T11:00:00-04:00')),
      ],
    });
    expect(switched.finished).toBeNull();
  });

  it('uses the server’s finished workday only for today', () => {
    const status = {
      employee: { id: 10, name: 'W' },
      clocked_in: false,
      open_session: null,
      finished_workday: {
        work_date: today,
        lunch: 'paid' as const,
        finished_at: '2026-03-10T17:00:00-04:00',
      },
    };
    const args = { statusFetchedAt: null, events: [], employeeId: 10 };
    expect(deriveAttendance({ ...args, status, today }).finished).toMatchObject({
      lunch: 'paid',
      provisional: false,
    });
    expect(deriveAttendance({ ...args, status, today: '2026-03-11' }).finished).toBeNull();
  });

  it('counts a group finish only for the employees it included', () => {
    const groupFinish = punch('clock_out', '2026-03-10T17:00:00-04:00', {
      employee_ids: [10, 40],
      finish_workday: {
        employees: [
          { employee_id: 10, lunch: 'paid' },
          { employee_id: 40, lunch: 'unpaid' },
        ],
      },
    });
    const view = deriveAttendance({
      status: null,
      statusFetchedAt: null,
      employeeId: 10,
      today,
      events: [pending(groupFinish)],
    });
    expect(view.finished).toMatchObject({ lunch: 'paid' });
  });
});
