import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useLocalSearchParams, useRouter } from 'expo-router';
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

import { createClient, updateClient } from '../api';
import {
  EMPTY_CLIENT_FORM,
  formFromClient,
  validateClientForm,
  type ClientFormErrors,
  type ClientFormValues,
} from '../client-form';
import { ClientsGate } from '../components/clients-gate';
import { clientKeys, useClient } from '../hooks';
import type { ClientDetail, ClientInput } from '../schemas';

export function NewClientScreen() {
  return (
    <ClientsGate>
      <ClientForm />
    </ClientsGate>
  );
}

export function EditClientScreen() {
  return (
    <ClientsGate>
      <EditClient />
    </ClientsGate>
  );
}

function EditClient() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const query = useClient(Number(id));
  if (!query.data) {
    return (
      <Screen>
        <QueryState
          isLoading={query.isPending}
          error={query.error ? describeError(query.error) : null}
        />
      </Screen>
    );
  }
  return <ClientForm client={query.data} />;
}

const YES_NO = [
  { value: 'yes', label: 'Yes' },
  { value: 'no', label: 'No' },
] as const;
const ACTIVE_INACTIVE = [
  { value: 'active', label: 'Active' },
  { value: 'inactive', label: 'Inactive' },
] as const;

function ClientForm({ client }: { client?: ClientDetail }) {
  const router = useRouter();
  const to = useRolePath();
  const queryClient = useQueryClient();
  const initial = client ? formFromClient(client) : EMPTY_CLIENT_FORM;
  const [values, setValues] = useState<ClientFormValues>(initial);
  const [errors, setErrors] = useState<ClientFormErrors>({});
  const [notice, setNotice] = useState<string | null>(null);

  const save = useMutation({
    mutationFn: (input: ClientInput) =>
      client ? updateClient(client.id, input) : createClient(input),
    onSuccess: async (saved) => {
      await queryClient.invalidateQueries({ queryKey: clientKeys.all });
      if (client) router.back();
      else router.replace(to(`/clients/${saved.id}`));
    },
  });

  function submit() {
    setNotice(null);
    const result = validateClientForm(values, client ? initial : undefined);
    setErrors(result.errors);
    if (Object.keys(result.errors).length) return;
    if (client && Object.keys(result.input).length === 0) {
      setNotice('Nothing has changed.');
      return;
    }
    save.mutate(result.input);
  }

  return (
    <Screen>
      {save.error ? <Banner tone="danger">{describeError(save.error)}</Banner> : null}
      {notice ? <Banner tone="info">{notice}</Banner> : null}
      <Card>
        <TextField
          label="Name"
          value={values.name}
          onChangeText={(name) => setValues((current) => ({ ...current, name }))}
          error={errors.name}
          testID="client-name"
        />
      </Card>
      <Card>
        <Heading>Uses Client Managers</Heading>
        <Segmented
          value={values.uses_client_managers ? 'yes' : 'no'}
          onChange={(value) =>
            setValues((current) => ({ ...current, uses_client_managers: value === 'yes' }))
          }
          options={[...YES_NO]}
        />
        <Body muted>
          When yes, employees choose a Client Manager at clock-in and each Client Manager is
          invoiced separately.
        </Body>
      </Card>
      {client ? (
        <Card>
          <Heading>Status</Heading>
          <Segmented
            value={values.is_active ? 'active' : 'inactive'}
            onChange={(value) =>
              setValues((current) => ({ ...current, is_active: value === 'active' }))
            }
            options={[...ACTIVE_INACTIVE]}
          />
          <Body muted>Clients are deactivated, never deleted.</Body>
        </Card>
      ) : null}
      <Button
        label={client ? 'Save changes' : 'Create client'}
        busy={save.isPending}
        testID="save-client"
        onPress={submit}
      />
    </Screen>
  );
}
