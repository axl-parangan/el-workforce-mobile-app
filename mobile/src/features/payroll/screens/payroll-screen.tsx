import { ComingSoonCard, MetricGrid } from '@/components/coming-soon';
import {
  Body,
  Card,
  EmptyState,
  Heading,
  Screen,
  SectionHeader,
  StatusBadge,
} from '@/components/ui';

/**
 * Placeholder: payroll runs and employee pay statements do not exist in the
 * API yet. The layout follows the design reference without inventing any
 * hours, pay amounts, periods or payment dates.
 */
export function PayrollScreen() {
  return (
    <Screen>
      <Card testID="payroll-current-period">
        <Heading>Current period</Heading>
        <Body muted>Pay periods are not available in the app yet.</Body>
        <MetricGrid
          cells={[
            { label: 'Hours', value: null },
            { label: 'Gross', value: null },
            { label: 'Net', value: null },
          ]}
        />
        <StatusBadge label="Not yet available" />
      </Card>

      <ComingSoonCard
        testID="payroll-coming-soon"
        title="Pay statements"
        message="Your attendance is recorded in Time Log. Pay periods, gross and net pay will appear here once payroll is processed in the app."
      />

      <SectionHeader>Recent pay periods</SectionHeader>
      <EmptyState
        testID="payroll-empty"
        title="No pay periods yet"
        message="Nothing is shown until real payroll records exist."
      />
    </Screen>
  );
}
