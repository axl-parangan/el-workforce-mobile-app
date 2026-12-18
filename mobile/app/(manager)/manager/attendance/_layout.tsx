import { Stack } from 'expo-router';

import { screen, stackScreenOptions } from '@/components/navigation';

export default function AttendanceLayout() {
  return (
    <Stack screenOptions={stackScreenOptions}>
      <Stack.Screen
        name="index"
        options={screen('Attendance', 'Sessions, exceptions and reviews.')}
      />
      <Stack.Screen name="[id]" options={{ title: 'Session' }} />
      <Stack.Screen
        name="corrections/index"
        options={screen('Corrections', 'Requests to fix attendance times.')}
      />
      <Stack.Screen name="corrections/[id]" options={{ title: 'Correction' }} />
      <Stack.Screen name="correct" options={{ title: 'Correct this session' }} />
      <Stack.Screen name="lunch" options={{ title: 'Change lunch' }} />
      <Stack.Screen name="client-manager" options={{ title: 'Change Client Manager' }} />
    </Stack>
  );
}
