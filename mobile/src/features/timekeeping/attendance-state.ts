import type { PendingEvent } from '@/offline/queue/pending-events';

import { workDateFor } from '@/lib/company-time';

import {
  compareByProcessingOrder,
  finishLunchFor,
  punchPayloadSchema,
  type Lunch,
  type PunchPayload,
} from './punch-events';
import { effectiveClockIn, type AttendanceStatus } from './schemas';

export type OpenSession = {
  jobId: number;
  since: string;
  /** Null while the clock-in exists only on this device. */
  sessionId: number | null;
};

export type FinishedWorkday = {
  workDate: string;
  lunch: Lunch;
  at: string;
  /** Finished on this phone; the server has not accepted it yet. */
  provisional: boolean;
};

export type AttendanceView = {
  open: OpenSession | null;
  /** True when the view depends on punches the server has not accepted yet. */
  provisional: boolean;
  /** Today's explicitly finished workday (company time), if any. */
  finished: FinishedWorkday | null;
};

/**
 * What the employee should see: the last server status, plus their own
 * punches the server has not reflected yet. Those are events still in the
 * outbox, and events accepted after the status snapshot was taken (e.g. an
 * online punch followed by losing the connection). Refused punches are
 * ignored. The server remains authoritative; this is a display hint.
 */
export function deriveAttendance({
  status,
  statusFetchedAt,
  events,
  employeeId,
  today = workDateFor(new Date()),
}: {
  status: AttendanceStatus | null;
  statusFetchedAt: string | null;
  /** The account's unsynced events and those settled after the snapshot. */
  events: PendingEvent[];
  employeeId: number | null;
  /** Today's work date in the company timezone. */
  today?: string;
}): AttendanceView {
  const session = status?.open_session;
  let open: OpenSession | null = session
    ? {
        jobId: session.job.id,
        // The effective clock-in: a corrected clock-in moves "Since" (ADR 013).
        since: effectiveClockIn(session) ?? '',
        sessionId: session.id,
      }
    : null;
  let provisional = false;
  const serverFinished = status?.finished_workday;
  let finished: FinishedWorkday | null =
    serverFinished && serverFinished.work_date === today
      ? {
          workDate: serverFinished.work_date,
          lunch: serverFinished.lunch,
          at: serverFinished.finished_at,
          provisional: false,
        }
      : null;

  const relevant: { payload: PunchPayload; sequence: number; unsynced: boolean }[] = [];
  for (const event of events) {
    const parsed = punchPayloadSchema.safeParse(event.payload);
    if (!parsed.success) continue;
    const payload = parsed.data;
    const unsynced = event.status === 'pending' || event.status === 'syncing';

    if (payload.employee_ids !== undefined) {
      // A group punch counts only if it included this employee.
      if (employeeId === null || !payload.employee_ids.includes(employeeId)) continue;
    }
    if (!unsynced) {
      if (event.status !== 'synced') continue;
      if (statusFetchedAt && event.updatedAt <= statusFetchedAt) continue;
      const mine = event.outcome?.results?.find((r) => r.employeeId === employeeId);
      const accepted = mine ? mine.status === 'accepted' : event.outcome?.results === undefined;
      if (!accepted) continue;
    }
    relevant.push({ payload, sequence: event.sequence, unsynced });
  }

  for (const { payload, unsynced } of relevant.sort(compareByProcessingOrder)) {
    if (payload.action_type === 'clock_in') {
      open = { jobId: payload.job_id, since: payload.captured_at, sessionId: null };
    } else if (!open || open.jobId === payload.job_id) {
      open = null;
      const lunch = finishLunchFor(payload, employeeId);
      const workDate = workDateFor(new Date(payload.captured_at));
      if (lunch && workDate === today) {
        finished = { workDate, lunch, at: payload.captured_at, provisional: unsynced };
      }
    }
    if (unsynced) provisional = true;
  }
  return { open, provisional, finished };
}
