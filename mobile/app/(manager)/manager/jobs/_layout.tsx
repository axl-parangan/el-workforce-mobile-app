import { Stack } from 'expo-router';

import { screen, stackScreenOptions } from '@/components/navigation';
import { TERMS } from '@/i18n/labels';

export default function JobsLayout() {
  return (
    <Stack screenOptions={stackScreenOptions}>
      <Stack.Screen name="index" options={screen('Jobs', 'Job sites, assignments and crews.')} />
      <Stack.Screen name="[id]/index" options={{ title: 'Job' }} />
      <Stack.Screen name="[id]/notes" options={{ title: 'Notes' }} />
      <Stack.Screen name="new" options={{ title: 'New job' }} />
      <Stack.Screen name="classify" options={{ title: 'Jobs to classify' }} />
      <Stack.Screen name="[id]/edit" options={{ title: 'Edit job' }} />
      <Stack.Screen name="[id]/client" options={{ title: 'Change client' }} />
      <Stack.Screen name="[id]/client-history" options={{ title: 'Client history' }} />
      <Stack.Screen name="[id]/crew" options={{ title: 'Crew' }} />
      <Stack.Screen name="[id]/assignments" options={{ title: 'Assignments' }} />
      <Stack.Screen name="[id]/lead-hand" options={{ title: TERMS.crewLeader }} />
    </Stack>
  );
}
