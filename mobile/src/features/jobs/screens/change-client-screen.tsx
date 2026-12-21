import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Stack, useLocalSearchParams, useRouter } from 'expo-router';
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
import { useAuth } from '@/features/auth/auth-provider';
import { useNetworkStatus } from '@/hooks/use-network-status';

import { changeJobClient } from '../api';
import { describeClientSide, describeTransition } from '../client-format';
import { ClientPicker, type ClientChoice } from '../components/client-picker';
import { useJob } from '../hooks';
import { jobPermissions } from '../permissions';
import { refreshAfterClientChange } from '../refresh';
import { JOB_KIND_LABELS, jobKindSchema, type Job, type JobKind } from '../schemas';

/** "Change client": the audited way to set a job's client or kind after it exists. */
export function ChangeClientScreen() {
  const { id, kind } = useLocalSearchParams<{ id: string; kind?: string }>();
  const { user } = useAuth();
  const query = useJob(Number(id));
  const job = query.data?.data;
  if (!job) {
    return (
      <Screen>
        <QueryState
          isLoading={query.isPending}
          error={query.error ? describeError(query.error) : null}
        />
      </Screen>
    );
  }
  if (!jobPermissions(user, job).canChangeClient) {
    return (
      <Screen>
        <Banner tone="danger" testID="change-client-refused">
          You can’t change this job’s client. Managers and Admins can change any job; a Crew Leader
          can change the client of a client job they lead.
        </Banner>
      </Screen>
    );
  }
  return <ChangeClientForm job={job} initialKind={kind === 'internal' ? 'internal' : undefined} />;
}

export function ChangeClientForm({ job, initialKind }: { job: Job; initialKind?: JobKind }) {
  const { user } = useAuth();
  const router = useRouter();
  const queryClient = useQueryClient();
  const { isOnline } = useNetworkStatus();
  const offline = isOnline === false;
  const allowed = jobPermissions(user, job);

  const [kind, setKind] = useState<JobKind>(
    initialKind && allowed.canChangeKind ? initialKind : job.kind,
  );
  const [client, setClient] = useState<ClientChoice | null>(job.client ? { ...job.client } : null);
  const [reason, setReason] = useState('');
  const [problem, setProblem] = useState<string | null>(null);
  const [unchanged, setUnchanged] = useState(false);

  const before = { kind: job.kind, client: job.client ?? null };
  const target = { kind, client: kind === 'internal' ? null : client };
  const requiresReason = job.client_change_requires_reason === true;

  const save = useMutation({
    mutationFn: () =>
      changeJobClient(job.id, {
        kind,
        client_id: kind === 'internal' ? null : (client?.id ?? null),
        reason: reason.trim(),
      }),
    onMutate: () => {
      setProblem(null);
      setUnchanged(false);
    },
    onSuccess: async (saved) => {
      // The server saves nothing for a no-op, so the job's timestamp is untouched.
      if (saved.updated_at === job.updated_at) {
        setUnchanged(true);
        return;
      }
      await refreshAfterClientChange(queryClient, job.id);
      router.back();
    },
  });

  function submit() {
    if (kind === 'client' && job.kind === 'internal' && !client) {
      setProblem('Choose an active client to make this job a client job.');
      return;
    }
    if (requiresReason && !reason.trim()) {
      setProblem('This job has attendance, so a reason is required.');
      return;
    }
    setProblem(null);
    save.mutate();
  }

  return (
    <Screen>
      <Stack.Screen options={{ title: `Change client · ${job.job_number}` }} />
      {save.error ? (
        <Banner tone="danger" testID="change-client-error">
          {describeError(save.error)}
        </Banner>
      ) : null}
      {problem ? (
        <Banner tone="danger" testID="change-client-problem">
          {problem}
        </Banner>
      ) : null}
      {unchanged ? (
        <Banner tone="info" testID="change-client-unchanged">
          No change: the job already had this client and kind.
        </Banner>
      ) : null}
      {offline ? (
        <Banner tone="warning" testID="change-client-offline">
          Changing a job’s client needs an internet connection.
        </Banner>
      ) : null}

      <Card>
        <Heading>{job.name}</Heading>
        <Body muted testID="change-client-current">
          Now: {describeClientSide(before.kind, before.client)}
        </Body>
      </Card>

      {allowed.canChangeKind ? (
        <Card>
          <Heading>Kind</Heading>
          <Segmented
            value={kind}
            onChange={setKind}
            options={jobKindSchema.options.map((option) => ({
              value: option,
              label: JOB_KIND_LABELS[option],
            }))}
          />
          <Body muted>Internal jobs have no client and are never invoiced.</Body>
        </Card>
      ) : null}

      {kind === 'client' ? (
        <Card testID="change-client-picker">
          <Heading>Client</Heading>
          <ClientPicker value={client} onChange={setClient} allowNone={allowed.canClearClient} />
          {!allowed.canClearClient ? (
            <Body muted>Only a Manager or Admin can remove a job’s client.</Body>
          ) : null}
        </Card>
      ) : null}

      <Card>
        <Heading>Reason</Heading>
        <TextField
          label={requiresReason ? 'Reason (required)' : 'Reason (optional)'}
          testID="change-client-reason"
          value={reason}
          onChangeText={setReason}
          multiline
          placeholder="For example: the contract was transferred"
        />
        <Body muted testID="reason-hint">
          {requiresReason
            ? 'This job has attendance, so a reason is required. It is kept in the history.'
            : 'No attendance yet, so a reason is optional. If one is given, it is kept in the history.'}
        </Body>
      </Card>

      <Card>
        <Body testID="change-client-summary">{describeTransition(before, target)}</Body>
      </Card>

      <Button
        label="Save"
        testID="change-client-save"
        busy={save.isPending}
        disabled={offline}
        onPress={submit}
      />
    </Screen>
  );
}
