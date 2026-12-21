import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useRouter } from 'expo-router';
import { useState } from 'react';

import { describeError } from '@/api/error-messages';
import {
  Banner,
  Body,
  Button,
  ListCard,
  ListRow,
  QueryState,
  SectionHeader,
  StatusBadge,
  TextField,
} from '@/components/ui';
import { useAuth } from '@/features/auth/auth-provider';
import { useRolePath } from '@/features/auth/capabilities';
import { useNetworkStatus } from '@/hooks/use-network-status';
import { confirmAction } from '@/lib/confirm';
import { formatDateTime } from '@/lib/company-time';

import { deactivateUser, reactivateUser, resendInvite, sendPasswordReset } from '../api';
import { InviteResult } from '../components/invite-result';
import { userKeys, useUserList } from '../hooks';
import {
  USER_STATUS_LABELS,
  USER_STATUS_TONES,
  type AdminUser,
  type IssuedInvite,
} from '../schemas';
import { ROLE_CHOICES } from '../user-form';
import { OFFLINE_USERS_MESSAGE } from './add-user-screen';

const roleLabel = (role: string) =>
  ROLE_CHOICES.find((choice) => choice.value === role)?.label ??
  (role === 'admin' ? 'Admin' : role);

export const DEACTIVATE_MESSAGE = (name: string) =>
  `${name} will no longer be able to sign in, and will be signed out everywhere. Their records stay.`;

/** Admin settings → Users: the list, search, Add user and each person's actions. Online only. */
export function UsersSection() {
  const router = useRouter();
  const to = useRolePath();
  const queryClient = useQueryClient();
  const { user: me } = useAuth();
  const { isOnline } = useNetworkStatus();
  const offline = isOnline === false;
  const [search, setSearch] = useState('');
  const [open, setOpen] = useState<number | null>(null);
  const [issued, setIssued] = useState<{ result: IssuedInvite; kind: 'invite' | 'reset' } | null>(
    null,
  );
  const query = useUserList({ search: search.trim() || undefined });
  const users = query.data?.results ?? [];

  const refresh = () => queryClient.invalidateQueries({ queryKey: userKeys.all });
  const showIssued = useMutation({
    mutationFn: ({ id, kind }: { id: number; kind: 'resend' | 'reset' }) =>
      kind === 'resend' ? resendInvite(id) : sendPasswordReset(id),
    onSuccess: async (result, { kind }) => {
      setIssued({ result, kind: kind === 'reset' ? 'reset' : 'invite' });
      await refresh();
    },
  });
  const change = useMutation({
    mutationFn: ({ id, active }: { id: number; active: boolean }) =>
      active ? reactivateUser(id) : deactivateUser(id),
    onSuccess: async () => {
      setIssued(null);
      await refresh();
    },
  });
  const error = showIssued.error ?? change.error;

  async function deactivate(user: AdminUser) {
    if (
      await confirmAction(
        `Deactivate ${user.name || user.email}?`,
        DEACTIVATE_MESSAGE(user.name || user.email),
        'Deactivate',
      )
    ) {
      change.mutate({ id: user.id, active: false });
    }
  }
  async function reactivate(user: AdminUser) {
    if (
      await confirmAction(
        `Reactivate ${user.name || user.email}?`,
        'They can sign in again with their password. If they never set one, resend the invitation.',
        'Reactivate',
      )
    ) {
      change.mutate({ id: user.id, active: true });
    }
  }
  async function reset(user: AdminUser) {
    if (
      await confirmAction(
        `Send a password reset to ${user.name || user.email}?`,
        'They get a link that works once for an hour. Using it signs them out everywhere.',
        'Send reset',
      )
    ) {
      showIssued.mutate({ id: user.id, kind: 'reset' });
    }
  }

  return (
    <>
      <SectionHeader>Users</SectionHeader>
      {offline ? (
        <Banner tone="warning" testID="users-offline">
          {OFFLINE_USERS_MESSAGE}
        </Banner>
      ) : null}
      <Button
        label="Add user"
        testID="add-user"
        disabled={offline}
        onPress={() => router.push(to('/users/new'))}
      />
      {issued ? (
        <InviteResult issued={issued.result} kind={issued.kind} onDone={() => setIssued(null)} />
      ) : null}
      {error ? (
        <Banner tone="danger" testID="users-error">
          {describeError(error)}
        </Banner>
      ) : null}
      <TextField
        label="Search users"
        testID="user-search"
        value={search}
        onChangeText={setSearch}
        autoCapitalize="none"
        placeholder="Name or email"
      />
      <QueryState
        isLoading={query.isPending}
        error={query.error ? describeError(query.error) : null}
        empty={query.isSuccess && users.length === 0}
        emptyText="No users match."
      />
      <ListCard testID="user-list">
        {users.map((user) => {
          const manageable = user.role !== 'admin' && user.id !== me?.id;
          return (
            <UserRow
              key={user.id}
              user={user}
              expanded={open === user.id}
              onToggle={() => setOpen((now) => (now === user.id ? null : user.id))}
            >
              {manageable ? (
                <>
                  {user.status === 'invited' || user.status === 'invite_expired' ? (
                    <Button
                      compact
                      variant="secondary"
                      label="Resend invite"
                      testID={`resend-${user.id}`}
                      disabled={offline}
                      busy={showIssued.isPending}
                      onPress={() => showIssued.mutate({ id: user.id, kind: 'resend' })}
                    />
                  ) : null}
                  {user.status === 'active' ? (
                    <Button
                      compact
                      variant="secondary"
                      label="Send password reset"
                      testID={`reset-${user.id}`}
                      disabled={offline}
                      onPress={() => void reset(user)}
                    />
                  ) : null}
                  {user.status === 'deactivated' ? (
                    <Button
                      compact
                      variant="secondary"
                      label="Reactivate"
                      testID={`reactivate-${user.id}`}
                      disabled={offline}
                      onPress={() => void reactivate(user)}
                    />
                  ) : (
                    <Button
                      compact
                      variant="danger"
                      label="Deactivate"
                      testID={`deactivate-${user.id}`}
                      disabled={offline}
                      onPress={() => void deactivate(user)}
                    />
                  )}
                </>
              ) : (
                <Body muted>
                  {user.id === me?.id
                    ? 'This is you.'
                    : 'Admin accounts are managed outside the app.'}
                </Body>
              )}
            </UserRow>
          );
        })}
      </ListCard>
      {query.data && query.data.count > users.length ? (
        <Body muted>
          Showing {users.length} of {query.data.count}. Search to narrow the list.
        </Body>
      ) : null}
    </>
  );
}

function UserRow({
  user,
  expanded,
  onToggle,
  children,
}: {
  user: AdminUser;
  expanded: boolean;
  onToggle: () => void;
  children: React.ReactNode;
}) {
  return (
    <>
      <ListRow
        testID={`user-${user.id}`}
        title={user.name || user.email}
        subtitle={[
          user.email,
          roleLabel(user.role),
          user.last_invite_sent ? `Invited ${formatDateTime(user.last_invite_sent)}` : null,
          user.last_login ? `Last sign-in ${formatDateTime(user.last_login)}` : null,
        ]
          .filter(Boolean)
          .join(' · ')}
        right={
          <StatusBadge
            label={USER_STATUS_LABELS[user.status]}
            tone={USER_STATUS_TONES[user.status]}
            testID={`user-status-${user.id}`}
          />
        }
        onPress={onToggle}
      />
      {expanded ? <>{children}</> : null}
    </>
  );
}
