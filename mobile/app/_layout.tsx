import { StatusBar } from 'expo-status-bar';

import { AppProviders } from '@/components/app-providers';
import { RootNavigator } from '@/navigation/root-navigator';

export default function RootLayout() {
  return (
    <AppProviders>
      {/* Light text on the blue brand and section headers. */}
      <StatusBar style="light" />
      <RootNavigator />
    </AppProviders>
  );
}
