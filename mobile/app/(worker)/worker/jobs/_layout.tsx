import { Stack } from 'expo-router';

import { screen, stackScreenOptions } from '@/components/navigation';

export default function JobsLayout() {
  return (
    <Stack screenOptions={stackScreenOptions}>
      <Stack.Screen name="index" options={screen('Jobs', 'Job sites, assignments and crews.')} />
      <Stack.Screen name="[id]/index" options={{ title: 'Job' }} />
      <Stack.Screen name="[id]/notes" options={{ title: 'Notes' }} />
      <Stack.Screen name="new" options={{ title: 'New job' }} />
    </Stack>
  );
}
