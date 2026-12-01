import { useQueryClient } from '@tanstack/react-query';
import { useRouter } from 'expo-router';
import { useState } from 'react';

import { describeError } from '@/api/error-messages';
import {
  Body,
  Button,
  ListCard,
  ListRow,
  QueryState,
  Screen,
  Segmented,
  StatusBadge,
  TextField,
} from '@/components/ui';
import { useRolePath } from '@/features/auth/capabilities';

import { ClientsGate } from '../components/clients-gate';
import { clientKeys, useClientList } from '../hooks';
import type { Client } from '../schemas';

type StatusFilter = 'active' | 'inactive' | 'all';

const STATUS_FILTERS: { value: StatusFilter; label: string }[] = [
  { value: 'active', label: 'Active' },
  { value: 'inactive', label: 'Inactive' },
  { value: 'all', label: 'All' },
];

export function clientSubtitle(client: Client): string {
  if (!client.uses_client_managers) return 'No Client Managers';
  const count = client.active_client_manager_count ?? 0;
  return count === 1 ? '1 active Client Manager' : `${count} active Client Managers`;
}

export function ClientsListScreen() {
  return (
    <ClientsGate>
      <ClientsList />
    </ClientsGate>
  );
}

function ClientsList() {
  const router = useRouter();
  const to = useRolePath();
  const queryClient = useQueryClient();
  const [search, setSearch] = useState('');
  const [status, setStatus] = useState<StatusFilter>('active');
  const query = useClientList({
    search: search.trim() || undefined,
    is_active: status === 'all' ? undefined : status === 'active',
  });
  const clients = query.data?.results ?? [];

  return (
    <Screen
      refreshing={false}
      onRefresh={() => void queryClient.invalidateQueries({ queryKey: clientKeys.all })}
    >
      <Button
        label="New client"
        variant="secondary"
        testID="new-client"
        onPress={() => router.push(to('/clients/new'))}
      />
      <TextField
        label="Search"
        placeholder="Client name"
        value={search}
        onChangeText={setSearch}
        autoCapitalize="none"
      />
      <Segmented value={status} onChange={setStatus} options={STATUS_FILTERS} />
      <QueryState
        isLoading={query.isPending}
        error={query.error ? describeError(query.error) : null}
        empty={query.isSuccess && clients.length === 0}
        emptyText="No clients match."
      />
      {clients.length ? (
        <ListCard>
          {clients.map((client) => (
            <ListRow
              key={client.id}
              testID={`client-${client.id}`}
              title={client.name}
              subtitle={clientSubtitle(client)}
              chevron
              onPress={() => router.push(to(`/clients/${client.id}`))}
              right={
                client.is_active ? undefined : (
                  <StatusBadge label="Inactive" testID={`client-${client.id}-inactive`} />
                )
              }
            />
          ))}
        </ListCard>
      ) : null}
      {query.data && query.data.count > clients.length ? (
        <Body muted>
          Showing {clients.length} of {query.data.count}. Refine the search to narrow the list.
        </Body>
      ) : null}
    </Screen>
  );
}
