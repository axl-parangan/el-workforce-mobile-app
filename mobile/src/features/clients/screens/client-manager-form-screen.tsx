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

import { createClientManager, updateClientManager } from '../api';
import {
  EMPTY_CLIENT_MANAGER_FORM,
  formFromClientManager,
  nameTaken,
  validateClientManagerForm,
  type ClientManagerFormErrors,
  type ClientManagerFormValues,
} from '../client-form';
import { ClientsGate } from '../components/clients-gate';
import { clientKeys, useClient } from '../hooks';
import type { ClientDetail, ClientManager, ClientManagerInput } from '../schemas';

export function NewClientManagerScreen() {
  return (
    <ClientsGate>
      <WithClient render={(client) => <ClientManagerForm client={client} />} />
    </ClientsGate>
  );
}

export function EditClientManagerScreen() {
  const { managerId } = useLocalSearchParams<{ managerId: string }>();
  return (
    <ClientsGate>
      <WithClient
        render={(client) => {
          const manager = client.client_managers.find((m) => m.id === Number(managerId));
          return manager ? (
            <ClientManagerForm key={manager.id} client={client} manager={manager} />
          ) : (
            <Screen>
              <Banner tone="danger">This Client Manager was not found.</Banner>
            </Screen>
          );
        }}
      />
    </ClientsGate>
  );
}

function WithClient({ render }: { render: (client: ClientDetail) => React.ReactNode }) {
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
  return <>{render(query.data)}</>;
}

const ACTIVE_INACTIVE = [
  { value: 'active', label: 'Active' },
  { value: 'inactive', label: 'Inactive' },
] as const;

function ClientManagerForm({ client, manager }: { client: ClientDetail; manager?: ClientManager }) {
  const router = useRouter();
  const to = useRolePath();
  const queryClient = useQueryClient();
  const initial = manager ? formFromClientManager(manager) : EMPTY_CLIENT_MANAGER_FORM;
  const [values, setValues] = useState<ClientManagerFormValues>(initial);
  const [errors, setErrors] = useState<ClientManagerFormErrors>({});
  const [notice, setNotice] = useState<string | null>(null);
  const [reactivated, setReactivated] = useState<string | null>(null);

  const save = useMutation({
    mutationFn: (input: ClientManagerInput) =>
      manager ? updateClientManager(manager.id, input) : createClientManager(client.id, input),
    onSuccess: async (saved) => {
      await queryClient.invalidateQueries({ queryKey: clientKeys.all });
      if ('reactivated' in saved && saved.reactivated === true) {
        setReactivated(saved.name);
        return;
      }
      router.back();
    },
  });

  const taken = nameTaken(save.error);
  const set = (field: 'name' | 'email' | 'phone') => (value: string) =>
    setValues((current) => ({ ...current, [field]: value }));

  function submit() {
    setNotice(null);
    const result = validateClientManagerForm(values, manager ? initial : undefined);
    setErrors(result.errors);
    if (Object.keys(result.errors).length) return;
    if (manager && Object.keys(result.input).length === 0) {
      setNotice('Nothing has changed.');
      return;
    }
    save.mutate(result.input);
  }

  if (reactivated) {
    return (
      <Screen>
        <Banner tone="success" testID="reactivated">
          {`${reactivated} was inactive and has been reactivated. Saved contact details were kept unless you entered new ones.`}
        </Banner>
        <Button label="Back to client" testID="back-to-client" onPress={() => router.back()} />
      </Screen>
    );
  }

  return (
    <Screen>
      {taken ? (
        <Card>
          <Banner tone="danger" testID="name-taken">
            {taken.isActive === false
              ? `${client.name} already has an inactive Client Manager with this name. Open it and reactivate it instead.`
              : `${client.name} already has a Client Manager with this name.`}
          </Banner>
          <Button
            label="Open existing Client Manager"
            variant="secondary"
            testID="open-existing"
            onPress={() =>
              router.replace(to(`/clients/${client.id}/managers/${taken.clientManagerId}`))
            }
          />
        </Card>
      ) : save.error ? (
        <Banner tone="danger">{describeError(save.error)}</Banner>
      ) : null}
      {notice ? <Banner tone="info">{notice}</Banner> : null}

      <Body muted>{client.name}</Body>
      <Card>
        <TextField
          label="Name"
          value={values.name}
          onChangeText={set('name')}
          error={errors.name}
          testID="client-manager-name"
        />
        <TextField
          label="Email"
          value={values.email}
          onChangeText={set('email')}
          placeholder="Optional"
          keyboardType="email-address"
          autoCapitalize="none"
          error={errors.email}
          testID="client-manager-email"
        />
        <TextField
          label="Phone"
          value={values.phone}
          onChangeText={set('phone')}
          placeholder="Optional"
          keyboardType="phone-pad"
          error={errors.phone}
          testID="client-manager-phone"
        />
        <Body muted>
          {manager
            ? 'Empty the email or phone to remove it.'
            : 'If this name belongs to an inactive Client Manager, it is reactivated. Empty email or phone fields keep its saved details.'}
        </Body>
      </Card>
      {manager ? (
        <Card>
          <Heading>Status</Heading>
          <Segmented
            value={values.is_active ? 'active' : 'inactive'}
            onChange={(value) =>
              setValues((current) => ({ ...current, is_active: value === 'active' }))
            }
            options={[...ACTIVE_INACTIVE]}
          />
          <Body muted>Client Managers are deactivated, never deleted.</Body>
        </Card>
      ) : null}
      <Button
        label={manager ? 'Save changes' : 'Add Client Manager'}
        busy={save.isPending}
        testID="save-client-manager"
        onPress={submit}
      />
    </Screen>
  );
}
