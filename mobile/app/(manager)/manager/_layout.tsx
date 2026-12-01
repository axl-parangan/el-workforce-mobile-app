import { Stack } from 'expo-router';

import { screen, stackScreenOptions } from '@/components/navigation';

/** Manager home: the dashboard, with each section pushed on a native stack. */
export default function ManagerLayout() {
  return (
    <Stack screenOptions={stackScreenOptions}>
      <Stack.Screen name="index" options={{ headerShown: false, title: 'Home' }} />
      <Stack.Screen name="time" options={screen('Time Log', 'Track shifts and hours on site.')} />
      <Stack.Screen name="team" options={screen('Team', 'Crew on the roster today.')} />
      <Stack.Screen
        name="reports"
        options={screen('Reports', 'Hours and activity across the crew.')}
      />
      <Stack.Screen
        name="invoicing"
        options={screen('Invoicing', 'Invoices sent and their status.')}
      />
      <Stack.Screen
        name="payroll"
        options={screen('Payroll', 'Pay periods, gross and net at a glance.')}
      />
      <Stack.Screen
        name="account"
        options={screen('My Account', 'Profile, sync status and sign-out.')}
      />
      <Stack.Screen name="jobs" options={{ headerShown: false }} />
      <Stack.Screen name="attendance" options={{ headerShown: false }} />
      <Stack.Screen name="history" options={{ headerShown: false }} />
      <Stack.Screen name="clients" options={{ headerShown: false }} />
    </Stack>
  );
}
