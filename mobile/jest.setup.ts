// Runtime configuration normally provided by mobile/.env.local.
process.env.EXPO_PUBLIC_API_URL = 'http://api.test/api/v1';

// The native SQLite module is unavailable under Jest. Database code is tested
// against Node's SQLite through src/test-utils/node-sqlite.ts instead.
jest.mock('expo-sqlite', () => ({
  useSQLiteContext: jest.fn(),
  SQLiteProvider: ({ children }: { children: unknown }) => children,
}));

// The app gets a SafeAreaProvider from Expo Router; tests use the library's mock.
jest.mock(
  'react-native-safe-area-context',
  () => jest.requireActual('react-native-safe-area-context/jest/mock').default,
);

// The native network module is unavailable under Jest: tests start online. A test
// that needs another state mocks `@/hooks/use-network-status` itself.
jest.mock('expo-network', () => ({
  useNetworkState: () => ({ isConnected: true, isInternetReachable: true }),
}));
