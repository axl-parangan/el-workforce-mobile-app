import type { QueryClient } from '@tanstack/react-query';

import { jobKeys } from './hooks';

/**
 * After a job's client or kind changed: refresh the job, every job list, the assignments cache and
 * the Client Manager options the clock-in screens read from it (`client` and `client_managers`
 * travel with the assignment). Online, the next clock-in on the job asks the Client Manager
 * question straight away; offline, after the next cache refresh.
 */
export async function refreshAfterClientChange(queryClient: QueryClient, jobId: number) {
  await Promise.all([
    queryClient.invalidateQueries({ queryKey: jobKeys.all }),
    queryClient.invalidateQueries({ queryKey: ['assignments'] }),
    queryClient.invalidateQueries({ queryKey: jobKeys.clientChanges(jobId) }),
  ]);
}
