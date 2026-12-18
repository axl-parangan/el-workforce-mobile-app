import { useState } from 'react';

import { Banner, Button } from '@/components/ui';
import { shareCsv } from '@/features/payroll/components/run-actions';
import { useNetworkStatus } from '@/hooks/use-network-status';

import { exportInvoiceCsv } from '../api';
import { describeInvoicingError } from '../format';

/** Managers and Admins: the invoice as a CSV in the TIME LOG layout, through the share sheet, under
 * the server's file name (draft, issued or credit note). */
export function ExportButton({ invoiceId }: { invoiceId: number }) {
  const { isOnline } = useNetworkStatus();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function share() {
    setError(null);
    setBusy(true);
    try {
      const { text, filename } = await exportInvoiceCsv(invoiceId);
      // The payroll helper's third argument only names the fallback file; the server's name wins.
      await shareCsv(text, filename, 'timelog');
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      {error ? (
        <Banner tone="danger" testID="export-error">
          {describeInvoicingError(error)}
        </Banner>
      ) : null}
      <Button
        label="Export CSV"
        variant="secondary"
        testID="invoice-export"
        disabled={isOnline === false}
        busy={busy}
        onPress={() => void share()}
      />
    </>
  );
}
