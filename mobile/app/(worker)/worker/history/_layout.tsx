import { Stack } from 'expo-router';

import { screen, stackScreenOptions } from '@/components/navigation';

export default function HistoryLayout() {
  return (
    <Stack screenOptions={stackScreenOptions}>
      <Stack.Screen
        name="index"
        options={screen('History', 'Your sessions and punches on this phone.')}
      />
      <Stack.Screen name="[id]" options={{ title: 'Session' }} />
      <Stack.Screen name="correct" options={{ title: 'Request correction' }} />
      <Stack.Screen name="lunch" options={{ title: 'Change lunch' }} />
      <Stack.Screen name="client-manager" options={{ title: 'Change Client Manager' }} />
    </Stack>
  );
}
