import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Stack, useRouter } from 'expo-router';
import { useState } from 'react';

import { describeError } from '@/api/error-messages';
import { Banner, Body, Card, Button, Heading, Screen, Segmented, TextField } from '@/components/ui';
import { useNetworkStatus } from '@/hooks/use-network-status';

import { inviteUser } from '../api';
import { EmployeeWithoutLoginPicker } from '../components/employee-picker';
import { InviteResult } from '../components/invite-result';
import { userKeys } from '../hooks';
import type { AssignableRole, IssuedInvite } from '../schemas';
import {
  EMPTY_USER_FORM,
  ROLE_CHOICES,
  validateUserForm,
  type UserFormErrors,
  type UserFormValues,
} from '../user-form';

export const OFFLINE_USERS_MESSAGE = 'Managing users needs an internet connection.';

/** "Add user": a new person (with an hourly rate) or an existing employee without a login. */
export function AddUserScreen() {
  const router = useRouter();
  const queryClient = useQueryClient();
  const { isOnline } = useNetworkStatus();
  const offline = isOnline === false;
  const [values, setValues] = useState<UserFormValues>(EMPTY_USER_FORM);
  const [errors, setErrors] = useState<UserFormErrors>({});
  const [chosenName, setChosenName] = useState('');
  const [issued, setIssued] = useState<IssuedInvite | null>(null);

  const set =
    <K extends keyof UserFormValues>(key: K) =>
    (value: UserFormValues[K]) =>
      setValues((now) => ({ ...now, [key]: value }));

  const save = useMutation({
    mutationFn: inviteUser,
    onSuccess: async (result) => {
      setIssued(result);
      await queryClient.invalidateQueries({ queryKey: userKeys.all });
    },
  });

  function submit() {
    const result = validateUserForm(values);
    setErrors(result.errors);
    if (result.input) save.mutate(result.input);
  }

  if (issued) {
    return (
      <Screen>
        <Stack.Screen options={{ title: 'User added' }} />
        <InviteResult issued={issued} onDone={() => router.back()} />
      </Screen>
    );
  }

  return (
    <Screen>
      <Stack.Screen options={{ title: 'Add user' }} />
      {offline ? (
        <Banner tone="warning" testID="users-offline">
          {OFFLINE_USERS_MESSAGE}
        </Banner>
      ) : null}
      {save.error ? (
        <Banner tone="danger" testID="add-user-error">
          {describeError(save.error)}
        </Banner>
      ) : null}

      <Segmented
        value={values.mode}
        onChange={(mode) => setValues((now) => ({ ...now, mode }))}
        options={[
          { value: 'new', label: 'New person' },
          { value: 'existing', label: 'Existing employee' },
        ]}
      />

      <Card>
        <TextField
          label="Email"
          testID="user-email"
          value={values.email}
          onChangeText={set('email')}
          autoCapitalize="none"
          autoCorrect={false}
          keyboardType="email-address"
          error={errors.email}
        />
        <Heading>Role</Heading>
        <Segmented<AssignableRole>
          value={values.role}
          onChange={set('role')}
          options={ROLE_CHOICES}
        />
      </Card>

      {values.mode === 'new' ? (
        <Card testID="new-person-fields">
          <TextField
            label="First name"
            testID="user-first-name"
            value={values.first_name}
            onChangeText={set('first_name')}
            error={errors.first_name}
          />
          <TextField
            label="Last name"
            testID="user-last-name"
            value={values.last_name}
            onChangeText={set('last_name')}
            error={errors.last_name}
          />
          <TextField
            label="Hourly rate"
            testID="user-hourly-rate"
            value={values.hourly_rate}
            onChangeText={set('hourly_rate')}
            keyboardType="decimal-pad"
            placeholder="24.50"
            error={errors.hourly_rate}
          />
          <TextField
            label="Employee number (optional)"
            testID="user-employee-number"
            value={values.employee_number}
            onChangeText={set('employee_number')}
            autoCapitalize="characters"
            error={errors.employee_number}
          />
        </Card>
      ) : (
        <Card testID="existing-employee-fields">
          <Heading>Existing employee without a login</Heading>
          <EmployeeWithoutLoginPicker
            value={values.employee_id}
            error={errors.employee_id}
            onChange={(id, name) => {
              set('employee_id')(id);
              setChosenName(name);
            }}
          />
          {chosenName && values.employee_id !== null ? (
            <Body testID="employee-selected">Selected: {chosenName}</Body>
          ) : null}
        </Card>
      )}

      <Body muted>
        They get an email with a link to set a password, then sign in on the app. You can also share
        the link yourself.
      </Body>
      <Button
        label="Add user"
        testID="add-user-save"
        busy={save.isPending}
        disabled={offline}
        onPress={submit}
      />
    </Screen>
  );
}
