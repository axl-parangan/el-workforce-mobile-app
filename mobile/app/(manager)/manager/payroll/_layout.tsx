import { Stack } from 'expo-router';

import { screen, stackScreenOptions } from '@/components/navigation';

export default function PayrollLayout() {
  return (
    <Stack screenOptions={stackScreenOptions}>
      <Stack.Screen name="index" options={screen('Payroll', 'Pay periods and payroll runs.')} />
      <Stack.Screen name="preview" options={{ title: 'Payroll preview' }} />
      <Stack.Screen name="runs/[id]" options={{ title: 'Payroll run' }} />
    </Stack>
  );
}
