import { useState } from 'react';
import { View } from 'react-native';

import { describeError } from '@/api/error-messages';
import { Body, ListCard, ListRow, QueryState, TextField } from '@/components/ui';

import { useEmployeesWithoutLogin } from '../hooks';

/** Pick one existing employee who has no login yet (search by name). */
export function EmployeeWithoutLoginPicker({
  value,
  onChange,
  error,
}: {
  value: number | null;
  onChange: (id: number, name: string) => void;
  error?: string;
}) {
  const [search, setSearch] = useState('');
  const query = useEmployeesWithoutLogin({ search: search.trim() || undefined });
  const employees = query.data?.results ?? [];
  return (
    <View style={{ gap: 8 }}>
      <TextField
        label="Search employees"
        testID="employee-search"
        value={search}
        onChangeText={setSearch}
        autoCapitalize="none"
        placeholder="Employee name"
      />
      <QueryState
        isLoading={query.isPending}
        error={query.error ? describeError(query.error) : null}
        empty={query.isSuccess && employees.length === 0}
        emptyText="Every employee already has a login."
      />
      <ListCard testID="employee-options">
        {employees.map((employee) => (
          <ListRow
            key={employee.id}
            testID={`employee-option-${employee.id}`}
            title={employee.name}
            subtitle={[
              value === employee.id ? 'Selected' : null,
              employee.employee_number ? `#${employee.employee_number}` : null,
            ]
              .filter(Boolean)
              .join(' · ')}
            onPress={() => onChange(employee.id, employee.name)}
          />
        ))}
      </ListCard>
      {error ? <Body testID="employee-error">{error}</Body> : null}
    </View>
  );
}
