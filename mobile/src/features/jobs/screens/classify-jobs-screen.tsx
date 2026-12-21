import { useQueryClient } from '@tanstack/react-query';
import { useRouter } from 'expo-router';
import { useState } from 'react';

import { describeError } from '@/api/error-messages';
import {
  Banner,
  Body,
  Button,
  Card,
  Heading,
  QueryState,
  Screen,
  Segmented,
  TextField,
} from '@/components/ui';
import { useRolePath } from '@/features/auth/capabilities';
import { useNetworkStatus } from '@/hooks/use-network-status';

import { changeJobClient } from '../api';
import { ClientPicker, type ClientChoice } from '../components/client-picker';
import { useJobList } from '../hooks';
import { refreshAfterClientChange } from '../refresh';
import type { Job } from '../schemas';

export const CLIENT_MANAGER_HINT =
  'Earlier sessions on this job have no Client Manager. Use a Client Manager correction (crew-wide) for unpaid periods.';

type Outcome = { state: 'done' | 'unchanged' | 'refused'; message: string; hint: boolean };
type Target = 'client' | 'internal';

/** Client jobs with no client yet, by job number. Managers and Admins only. */
export function useJobsToClassify() {
  const query = useJobList({ kind: 'client', client_pending: true }, true);
  const jobs = [...(query.data?.results ?? [])].sort((a, b) =>
    a.job_number.localeCompare(b.job_number, undefined, { numeric: true }),
  );
  return { query, jobs, count: query.data?.count ?? 0 };
}

export function ClassifyJobsScreen() {
  const router = useRouter();
  const to = useRolePath();
  const queryClient = useQueryClient();
  const { isOnline } = useNetworkStatus();
  const offline = isOnline === false;
  const { query, jobs } = useJobsToClassify();

  const [selected, setSelected] = useState<number[]>([]);
  const [target, setTarget] = useState<Target>('client');
  const [client, setClient] = useState<ClientChoice | null>(null);
  const [reason, setReason] = useState('');
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [tried, setTried] = useState<Job[]>([]);
  const [results, setResults] = useState<Record<number, Outcome>>({});

  const toggle = (id: number) =>
    setSelected((now) => (now.includes(id) ? now.filter((x) => x !== id) : [...now, id]));

  async function apply() {
    const chosen = jobs.filter((job) => selected.includes(job.id));
    if (chosen.length === 0) return setProblem('Select at least one job.');
    if (target === 'client' && !client) return setProblem('Choose a client, or Internal.');
    if (!reason.trim() && chosen.some((job) => job.client_change_requires_reason === true)) {
      return setProblem('Some of these jobs have attendance, so a reason is required.');
    }
    setProblem(null);
    setBusy(true);
    const next: Record<number, Outcome> = {};
    setTried((now) => [...now.filter((t) => !chosen.some((c) => c.id === t.id)), ...chosen]);
    for (const job of chosen) {
      try {
        const saved = await changeJobClient(job.id, {
          kind: target,
          client_id: target === 'client' ? (client?.id ?? null) : null,
          reason: reason.trim(),
        });
        // The server saves nothing for a no-op, so the timestamp is untouched.
        next[job.id] =
          saved.updated_at === job.updated_at
            ? { state: 'unchanged', message: 'No change', hint: false }
            : {
                state: 'done',
                message: 'Done',
                hint:
                  target === 'client' &&
                  client?.uses_client_managers === true &&
                  job.client_change_requires_reason === true,
              };
      } catch (error) {
        next[job.id] = { state: 'refused', message: describeError(error), hint: false };
      }
      setResults({ ...next });
    }
    setBusy(false);
    setSelected([]);
    await Promise.all(chosen.map((job) => refreshAfterClientChange(queryClient, job.id)));
  }

  // A job that was just classified leaves the server's list once it refreshes; its result stays.
  const shown: Job[] = [...jobs, ...tried.filter((t) => !jobs.some((job) => job.id === t.id))];

  return (
    <Screen refreshing={query.isRefetching} onRefresh={() => void query.refetch()}>
      <QueryState
        isLoading={query.isPending}
        error={query.error ? describeError(query.error) : null}
        empty={query.isSuccess && shown.length === 0}
        emptyText="Every client job has a client."
      />
      {offline ? (
        <Banner tone="warning" testID="classify-offline">
          Classifying jobs needs an internet connection.
        </Banner>
      ) : null}
      {problem ? (
        <Banner tone="danger" testID="classify-problem">
          {problem}
        </Banner>
      ) : null}

      {shown.map((job) => {
        const result = results[job.id];
        const isSelected = selected.includes(job.id);
        return (
          <Card key={job.id} testID={`classify-${job.id}`}>
            <Heading>
              {job.job_number} · {job.name}
            </Heading>
            <Body muted>
              {[
                job.site || null,
                job.lead_hand ? `Lead hand: ${job.lead_hand.name}` : 'No lead hand',
              ]
                .filter(Boolean)
                .join(' · ')}
            </Body>
            {result ? (
              <>
                <Body testID={`result-${job.id}`}>
                  {result.state === 'refused' ? `Refused: ${result.message}` : result.message}
                </Body>
                {result.hint ? (
                  <Body muted testID={`hint-${job.id}`}>
                    {CLIENT_MANAGER_HINT}
                  </Body>
                ) : null}
              </>
            ) : null}
            <Button
              label={isSelected ? 'Selected' : 'Select'}
              variant={isSelected ? 'primary' : 'secondary'}
              testID={`select-${job.id}`}
              onPress={() => toggle(job.id)}
            />
            <Button
              label="Set client"
              variant="secondary"
              testID={`set-client-${job.id}`}
              disabled={offline}
              onPress={() => router.push(to(`/jobs/${job.id}/client`))}
            />
            <Button
              label="Mark internal"
              variant="secondary"
              testID={`mark-internal-${job.id}`}
              disabled={offline}
              onPress={() => router.push(to(`/jobs/${job.id}/client?kind=internal`))}
            />
          </Card>
        );
      })}

      {shown.length ? (
        <Card testID="classify-bulk">
          <Heading>Apply to {selected.length} selected</Heading>
          <Segmented
            value={target}
            onChange={setTarget}
            options={[
              { value: 'client', label: 'A client' },
              { value: 'internal', label: 'Internal' },
            ]}
          />
          {target === 'client' ? (
            <ClientPicker value={client} onChange={setClient} allowNone={false} />
          ) : (
            <Body muted>Internal jobs have no client and are never invoiced.</Body>
          )}
          <TextField
            label="Reason (required for jobs with attendance)"
            testID="classify-reason"
            value={reason}
            onChangeText={setReason}
            multiline
          />
          <Button
            label="Apply"
            testID="classify-apply"
            busy={busy}
            disabled={offline}
            onPress={() => void apply()}
          />
        </Card>
      ) : null}
    </Screen>
  );
}
