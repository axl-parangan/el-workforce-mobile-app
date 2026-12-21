import { View } from 'react-native';
import { useState } from 'react';

import { describeError } from '@/api/error-messages';
import { Body, ListCard, ListRow, QueryState, TextField } from '@/components/ui';
import { useClientList } from '@/features/clients/hooks';

export type ClientChoice = { id: number; name: string; uses_client_managers: boolean };

/**
 * Pick one **active** client (search by name), or "No client yet". Needs `clients.view` (Crew
 * Leaders, Managers, Admins). Online only: the list comes from the server.
 */
export function ClientPicker({
  value,
  onChange,
  allowNone = true,
  noneLabel = 'No client yet',
}: {
  value: ClientChoice | null;
  onChange: (client: ClientChoice | null) => void;
  allowNone?: boolean;
  noneLabel?: string;
}) {
  const [search, setSearch] = useState('');
  const query = useClientList({ search: search.trim() || undefined, is_active: true });
  const clients = query.data?.results ?? [];

  return (
    <View style={{ gap: 8 }}>
      <TextField
        label="Search clients"
        testID="client-search"
        value={search}
        onChangeText={setSearch}
        autoCapitalize="none"
        placeholder="Client name"
      />
      <QueryState
        isLoading={query.isPending}
        error={query.error ? describeError(query.error) : null}
        empty={query.isSuccess && clients.length === 0 && !allowNone}
        emptyText="No active clients match."
      />
      <ListCard testID="client-options">
        {allowNone ? (
          <ListRow
            testID="client-option-none"
            title={noneLabel}
            subtitle={value === null ? 'Selected' : undefined}
            onPress={() => onChange(null)}
          />
        ) : null}
        {clients.map((client) => (
          <ListRow
            key={client.id}
            testID={`client-option-${client.id}`}
            title={client.name}
            subtitle={[
              value?.id === client.id ? 'Selected' : null,
              client.uses_client_managers ? 'Uses Client Managers' : null,
            ]
              .filter(Boolean)
              .join(' · ')}
            onPress={() =>
              onChange({
                id: client.id,
                name: client.name,
                uses_client_managers: client.uses_client_managers,
              })
            }
          />
        ))}
      </ListCard>
      {value ? (
        <Body testID="client-selected">Selected: {value.name}</Body>
      ) : (
        <Body muted testID="client-selected">
          {allowNone ? `${noneLabel} selected.` : 'Choose a client.'}
        </Body>
      )}
    </View>
  );
}
