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
    </Stack>
  );
}
