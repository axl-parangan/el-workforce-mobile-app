import { Stack } from 'expo-router';

import { screen, stackScreenOptions } from '@/components/navigation';

/** Admin home: the dashboard, with each section pushed on a native stack. */
export default function AdminLayout() {
  return (
    <Stack screenOptions={stackScreenOptions}>
      <Stack.Screen name="index" options={{ headerShown: false, title: 'Home' }} />
      <Stack.Screen name="time" options={screen('Time Log', 'Track shifts and hours on site.')} />
      <Stack.Screen name="team" options={screen('Team', 'Crew on the roster today.')} />
      <Stack.Screen
        name="reports"
        options={screen('Reports', 'Hours and activity across the crew.')}
      />
      <Stack.Screen name="invoicing" options={{ headerShown: false }} />
      <Stack.Screen name="payroll" options={{ headerShown: false }} />
      <Stack.Screen
        name="account"
        options={screen('Admin settings', 'Profile, users, sync status and sign-out.')}
      />
      <Stack.Screen name="jobs" options={{ headerShown: false }} />
      <Stack.Screen name="attendance" options={{ headerShown: false }} />
      <Stack.Screen name="history" options={{ headerShown: false }} />
      <Stack.Screen name="clients" options={{ headerShown: false }} />
      <Stack.Screen name="users/new" options={{ title: 'Add user' }} />
    </Stack>
  );
}
