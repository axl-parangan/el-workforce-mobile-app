import { Stack } from 'expo-router';

import { screen, stackScreenOptions } from '@/components/navigation';

export default function ClientsLayout() {
  return (
    <Stack screenOptions={stackScreenOptions}>
      <Stack.Screen
        name="index"
        options={screen('Clients', 'Clients and their Client Managers.')}
      />
      <Stack.Screen name="new" options={{ title: 'New client' }} />
      <Stack.Screen name="[id]/index" options={{ title: 'Client' }} />
      <Stack.Screen name="[id]/edit" options={{ title: 'Edit client' }} />
      <Stack.Screen name="[id]/managers/new" options={{ title: 'New Client Manager' }} />
      <Stack.Screen name="[id]/managers/[managerId]" options={{ title: 'Client Manager' }} />
    </Stack>
  );
}
