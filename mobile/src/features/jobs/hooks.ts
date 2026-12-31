import { useQuery } from '@tanstack/react-query';
import { z } from 'zod';

import { CacheKeys } from '@/offline/repositories/reference-cache';
import { useCachedQuery } from '@/offline/use-cached-query';

import {
  getJob,
  listJobClientChanges,
  listJobNotes,
  listAllAssignedJobs,
  listAllMyAssignments,
  listAllVisibleJobs,
  listJobAssignments,
  listJobs,
  listMyAssignmentHistory,
} from './api';
import { assignmentSchema, jobNotesSchema, jobSchema } from './schemas';

export const jobKeys = {
  all: ['jobs'] as const,
  assigned: ['jobs', 'assigned'] as const,
  visible: ['jobs', 'visible'] as const,
  list: (params: object) => ['jobs', 'list', params] as const,
  detail: (id: number) => ['jobs', 'detail', id] as const,
  assignments: (jobId: number, status: string) => ['jobs', jobId, 'assignments', status] as const,
  clientChanges: (id: number) => ['jobs', 'client-changes', id] as const,
  notes: (id: number) => ['jobs', 'notes', id] as const,
  myAssignments: ['assignments', 'mine'] as const,
  myAssignmentHistory: ['assignments', 'mine', 'history'] as const,
};

/** The caller's active assignments: the offline source of jobs they can clock in to. */
export function useMyAssignments() {
  return useCachedQuery({
    cacheKey: CacheKeys.myAssignments,
    queryKey: jobKeys.myAssignments,
    fetcher: listAllMyAssignments,
    schema: z.array(assignmentSchema),
  });
}

/** Jobs the caller is actively assigned to (any role), cached offline. */
export function useAssignedJobs() {
  return useCachedQuery({
    cacheKey: CacheKeys.assignedJobs,
    queryKey: jobKeys.assigned,
    fetcher: listAllAssignedJobs,
    schema: z.array(jobSchema),
  });
}

/** Every job the caller may see, cached offline (the Employee Jobs screen). */
export function useVisibleJobs() {
  return useCachedQuery({
    cacheKey: CacheKeys.visibleJobs,
    queryKey: jobKeys.visible,
    fetcher: listAllVisibleJobs,
    schema: z.array(jobSchema),
  });
}

/** The caller's own assignments in every status (online). */
export function useMyAssignmentHistory(enabled = true) {
  return useQuery({
    queryKey: jobKeys.myAssignmentHistory,
    queryFn: listMyAssignmentHistory,
    enabled,
  });
}

export function useJob(id: number) {
  return useCachedQuery({
    cacheKey: CacheKeys.job(id),
    queryKey: jobKeys.detail(id),
    fetcher: () => getJob(id),
    schema: jobSchema,
    enabled: Number.isInteger(id),
  });
}

/** Company-wide job search (Managers and Admins). Online only. */
export function useJobList(
  params: {
    search?: string;
    status?: string;
    client_id?: number;
    kind?: string;
    client_pending?: boolean;
  },
  enabled: boolean,
) {
  return useQuery({
    queryKey: jobKeys.list(params),
    queryFn: () => listJobs({ ...params, page_size: 100 }),
    enabled,
  });
}

export function useJobAssignments(jobId: number, status: 'active' | 'all', enabled = true) {
  return useQuery({
    queryKey: jobKeys.assignments(jobId, status),
    queryFn: () => listJobAssignments(jobId, status),
    enabled,
  });
}

/** A job's client history (online only). */
export function useClientChanges(jobId: number, enabled = true) {
  return useQuery({
    queryKey: jobKeys.clientChanges(jobId),
    queryFn: () => listJobClientChanges(jobId),
    enabled: enabled && Number.isInteger(jobId),
  });
}

/** A job's notes: the last list is kept on the device, so reading works offline. */
export function useJobNotes(jobId: number) {
  return useCachedQuery({
    cacheKey: CacheKeys.notes(jobId),
    queryKey: jobKeys.notes(jobId),
    fetcher: () => listJobNotes(jobId),
    schema: jobNotesSchema,
    enabled: Number.isInteger(jobId),
  });
}
