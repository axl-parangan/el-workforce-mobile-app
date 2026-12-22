import { useState } from 'react';
import { Alert } from 'react-native';

import {
  Avatar,
  Banner,
  Button,
  ListCard,
  ListRow,
  Screen,
  SectionHeader,
  StatusBadge,
} from '@/components/ui';
import { useAuth } from '@/features/auth/auth-provider';
import { Capability, can } from '@/features/auth/capabilities';
import { ROLE_LABELS } from '@/features/auth/schemas';
import { SyncStatus } from '@/features/timekeeping/components/sync-status';
import { UsersSection } from '@/features/users/screens/users-section';
import { useOutboxCounts } from '@/offline/hooks';

export const SIGN_OUT_WITH_PENDING_MESSAGE = (count: number) =>
  `${count === 1 ? '1 punch' : `${count} punches`} recorded with this account ${
    count === 1 ? 'has' : 'have'
  } not been sent yet. ${count === 1 ? 'It stays' : 'They stay'} on this phone and will be sent the next time you sign in with this account. Another account signing in on this phone will not send ${
    count === 1 ? 'it' : 'them'
  }.`;

/** "My account"; for Admins (who manage users) it is "Admin settings" with a Users section. */
export function AccountScreen() {
  const { user, signOut } = useAuth();
  const counts = useOutboxCounts();
  const [busy, setBusy] = useState(false);

  if (!user) return null;
  const fullName = [user.first_name, user.last_name].filter(Boolean).join(' ');

  async function doSignOut() {
    setBusy(true);
    try {
      await signOut();
    } finally {
      setBusy(false);
    }
  }

  function requestSignOut() {
    const unsynced = counts.data?.unsynced ?? 0;
    if (unsynced === 0) {
      void doSignOut();
      return;
    }
    // M10: warn and confirm; pending punches are never deleted.
    Alert.alert('Punches not sent yet', SIGN_OUT_WITH_PENDING_MESSAGE(unsynced), [
      { text: 'Stay signed in', style: 'cancel' },
      { text: 'Sign out', style: 'destructive', onPress: () => void doSignOut() },
    ]);
  }

  const displayName = user.employee?.name ?? (fullName || user.email);

  return (
    <Screen>
      <ListCard>
        <ListRow
          testID="account-profile"
          left={<Avatar name={displayName} />}
          title={displayName}
          subtitle={user.email}
          right={<StatusBadge label={ROLE_LABELS[user.role]} tone="info" />}
        />
      </ListCard>
      {user.employee ? null : (
        <Banner tone="warning">
          No employee record is linked to this account, so you cannot clock in.
        </Banner>
      )}
      {can(user, Capability.accountsManageStaff) ? <UsersSection /> : null}
      <SectionHeader>Sync</SectionHeader>
      <SyncStatus showWhenClear />
      <SectionHeader>Session</SectionHeader>
      <Button
        label="Sign out"
        variant="secondary"
        busy={busy}
        testID="sign-out"
        onPress={requestSignOut}
      />
    </Screen>
  );
}
