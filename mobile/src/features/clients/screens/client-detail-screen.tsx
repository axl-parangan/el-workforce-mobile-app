import { Stack, useLocalSearchParams, useRouter } from 'expo-router';

import { describeError } from '@/api/error-messages';
import {
  Body,
  Button,
  Card,
  Heading,
  ListCard,
  ListRow,
  QueryState,
  Screen,
  StatusBadge,
} from '@/components/ui';
import { useRolePath } from '@/features/auth/capabilities';

import { ClientsGate } from '../components/clients-gate';
import { useClient } from '../hooks';
import type { ClientDetail, ClientManager } from '../schemas';

export function ClientDetailScreen() {
  return (
    <ClientsGate>
      <ClientDetailContent />
    </ClientsGate>
  );
}

function ClientDetailContent() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const query = useClient(Number(id));
  const client = query.data;

  return (
    <Screen refreshing={query.isRefetching} onRefresh={() => void query.refetch()}>
      <Stack.Screen options={{ title: client?.name ?? 'Client' }} />
      <QueryState
        isLoading={query.isPending}
        error={query.error ? describeError(query.error) : null}
      />
      {client ? <ClientDetails client={client} /> : null}
    </Screen>
  );
}

function contactLine(manager: ClientManager): string {
  return [manager.email, manager.phone].filter(Boolean).join(' · ') || 'No contact details';
}

function ClientDetails({ client }: { client: ClientDetail }) {
  const router = useRouter();
  const to = useRolePath();
  const active = client.client_managers.filter((manager) => manager.is_active);
  const inactive = client.client_managers.filter((manager) => !manager.is_active);
  const open = (manager: ClientManager) =>
    router.push(to(`/clients/${client.id}/managers/${manager.id}`));

  return (
    <>
      <Card>
        <Heading>{client.name}</Heading>
        <Body testID="client-status">{client.is_active ? 'Active' : 'Inactive'}</Body>
        <Body muted testID="client-uses-managers">
          {client.uses_client_managers
            ? 'Work is invoiced separately per Client Manager.'
            : 'This client does not use Client Managers.'}
        </Body>
      </Card>
      <Button
        label="Edit client"
        variant="secondary"
        testID="edit-client"
        onPress={() => router.push(to(`/clients/${client.id}/edit`))}
      />

      <Heading>Client Managers</Heading>
      {!client.uses_client_managers && client.client_managers.length > 0 ? (
        <Body muted>
          This client is set not to use Client Managers, so these are not offered at clock-in.
        </Body>
      ) : null}
      {active.length ? (
        <ListCard testID="active-client-managers">
          {active.map((manager) => (
            <ListRow
              key={manager.id}
              testID={`client-manager-${manager.id}`}
              title={manager.name}
              subtitle={contactLine(manager)}
              chevron
              onPress={() => open(manager)}
            />
          ))}
        </ListCard>
      ) : (
        <Body muted>No active Client Managers.</Body>
      )}
      {inactive.length ? (
        <>
          <Body muted>Inactive</Body>
          <ListCard testID="inactive-client-managers">
            {inactive.map((manager) => (
              <ListRow
                key={manager.id}
                testID={`client-manager-${manager.id}`}
                title={manager.name}
                subtitle={contactLine(manager)}
                onPress={() => open(manager)}
                right={<StatusBadge label="Inactive" />}
                chevron
              />
            ))}
          </ListCard>
        </>
      ) : null}
      <Button
        label="Add Client Manager"
        testID="add-client-manager"
        onPress={() => router.push(to(`/clients/${client.id}/managers/new`))}
      />
    </>
  );
}
