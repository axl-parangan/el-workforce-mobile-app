import { Stack } from 'expo-router';

import { screen, stackScreenOptions } from '@/components/navigation';

export default function InvoicingLayout() {
  return (
    <Stack screenOptions={stackScreenOptions}>
      <Stack.Screen
        name="index"
        options={screen('Invoicing', 'Pay periods, invoices and credit notes.')}
      />
      <Stack.Screen name="periods/[start]" options={{ title: 'Period invoicing' }} />
      <Stack.Screen name="invoices/[id]" options={{ title: 'Invoice' }} />
    </Stack>
  );
}
