import type { ClientManagerOption } from './schemas';

/** What a punch needs to know about a job to decide whether to ask for a Client Manager. */
type JobWithManagers = {
  client?: { uses_client_managers: boolean } | null;
  client_managers?: ClientManagerOption[];
};

/**
 * The Client Managers to offer when clocking in to ``job`` (ADR 012, Phase 4 revised), or an
 * empty list when no question is asked: the job's client does not use Client Managers, has no
 * active one, or the cached job predates the field (an old cache entry or an older server).
 */
export function clientManagersToAsk(
  job: JobWithManagers | null | undefined,
): ClientManagerOption[] {
  if (!job?.client?.uses_client_managers) return [];
  return job.client_managers ?? [];
}

/**
 * The answer to the question: a Client Manager id, or `null` for an explicit "Not sure" (sent as
 * `client_manager_id: null`, so the server and the app can tell it from an old event with no
 * field). `undefined` means no question was asked, so nothing is sent.
 */
export type ClientManagerAnswer = number | null | undefined;
