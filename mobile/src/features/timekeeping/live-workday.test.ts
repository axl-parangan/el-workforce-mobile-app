/**
 * Finishing a workday against a running backend, through the app's real
 * outbox, sync runner, wire format and schemas. Skipped unless LIVE_API_URL
 * is set. Uses the demo LeadHand on a random past date.
 */
import { runMigrations } from '@/offline/migrations';
import {
  enqueuePendingEvents,
  listPendingEvents,
  markEventForRetry,
  markEventRejected,
  markEventsSyncing,
  markEventSynced,
} from '@/offline/queue/pending-events';
import { runSync, type SyncDeps } from '@/offline/sync/sync-runner';
import { get, live, request, signIn, type Account } from '@/test-utils/live-api';
import { openTestDatabase, type TestDatabase } from '@/test-utils/node-sqlite';

import { toSyncEvent, type PunchPayload } from './punch-events';
import { paginatedSchema } from '@/api/pagination';
import { sessionSchema, syncResponseSchema } from './schemas';

function uuid(): string {
  return 'xxxxxxxx-xxxx-4xxx-8xxx-xxxxxxxxxxxx'.replace(/x/g, () =>
    Math.floor(Math.random() * 16).toString(16),
  );
}

live('finishing a workday against the live backend', () => {
  let db: TestDatabase;
  let lead: Account;
  let jobId: number;
  // A random past winter date (EST, UTC-5) so repeated runs do not collide.
  const date = new Date(Date.UTC(2023, 0, 2) + Math.floor(Math.random() * 60) * 86400000)
    .toISOString()
    .slice(0, 10);

  beforeAll(async () => {
    lead = await signIn('demo.lead@example.com', 'Demo-lead-2026');
    const status = await get(lead, '/timekeeping/status/');
    if (status.clocked_in) throw new Error('demo.lead is clocked in; clock out first.');
    const active = await get(lead, '/jobs/?assigned_to_me=true&status=active');
    if (!active.results.length) throw new Error('demo.lead has no active assigned job.');
    jobId = active.results[0].id;
  });

  beforeEach(async () => {
    db = openTestDatabase();
    await runMigrations(db);
  });
  afterEach(() => db?.close());

  function deps(): SyncDeps {
    return {
      getOwner: () => lead.userId,
      listPending: (userId, limit) => listPendingEvents(db, userId, limit),
      markSyncing: (ids) => markEventsSyncing(db, ids),
      markSynced: (id, outcome) => markEventSynced(db, id, outcome),
      markRejected: (id, error, outcome) => markEventRejected(db, id, error, outcome),
      markRetry: (id, error) => markEventForRetry(db, id, error),
      upload: async (events) =>
        syncResponseSchema.parse(
          (
            await request('POST', '/timekeeping/sync/', {
              token: lead.token,
              body: { events: events.map(toSyncEvent) },
            })
          ).json,
        ),
    };
  }

  function punch(action: PunchPayload['action_type'], time: string, extra = {}): PunchPayload {
    return {
      event_id: uuid(),
      action_type: action,
      job_id: jobId,
      captured_at: `${date}T${time}:00-05:00`,
      location: null,
      ...extra,
    };
  }

  it('syncs an offline finish once, refuses a later clock-in, and conflicts on a changed lunch', async () => {
    const final = punch('clock_out', '17:00', { finish_workday: { lunch: 'paid' } });
    await enqueuePendingEvents(
      db,
      lead.userId,
      [punch('clock_in', '08:00'), final].map((payload) => ({
        type: 'punch' as const,
        id: payload.event_id,
        payload,
      })),
    );

    expect(await runSync(deps())).toMatchObject({ synced: 2, rejected: 0 });
    // Repeat the whole upload (as if the response was lost): replayed, not duplicated.
    await db.runAsync(`UPDATE pending_events SET status = 'pending'`);
    expect(await runSync(deps())).toMatchObject({ synced: 2, rejected: 0 });

    const sessions = paginatedSchema(sessionSchema).parse(
      await get(lead, `/timekeeping/sessions/?work_date_from=${date}&work_date_to=${date}`),
    );
    expect(sessions.results).toHaveLength(1);
    expect(sessions.results[0]!.workday).toMatchObject({
      lunch: 'paid',
      is_final_session: true,
    });
    expect(sessions.results[0]!.duration_seconds).toBe(9 * 3600); // actual time untouched

    // A clock-in after the finish is refused.
    const later = punch('clock_in', '18:00');
    await enqueuePendingEvents(db, lead.userId, [
      { type: 'punch', id: later.event_id, payload: later },
    ]);
    expect(await runSync(deps())).toMatchObject({ rejected: 1 });
    const [refused] = await db.getAllAsync<{ outcome: string }>(
      `SELECT outcome FROM pending_events WHERE id = ?`,
      later.event_id,
    );
    expect(JSON.parse(refused!.outcome)).toMatchObject({ code: 'workday_finished' });

    // Reusing the final event id with another lunch is a conflict, never a second credit.
    const changed = await request('POST', '/timekeeping/clock-out/', {
      token: lead.token,
      body: { ...toSyncEvent(final), action_type: undefined, finish_workday: { lunch: 'unpaid' } },
    });
    expect(changed.status).toBe(409);
    expect(changed.json.error.code).toBe('idempotency_key_conflict');
  });
});
