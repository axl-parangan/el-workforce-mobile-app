import { File, Paths } from 'expo-file-system';
import * as Sharing from 'expo-sharing';
import { Share } from 'react-native';

/** The system share sheet, shared by payroll and invoicing exports and by invite links. */

const CSV_MIME = 'text/csv';
const CSV_UTI = 'public.comma-separated-values-text';
const BOM = '\uFEFF';

/** The server's file name, made safe for the cache directory. */
export function safeCsvName(filename: string | null, kind: string): string {
  const base = (filename ?? `payroll_${kind}.csv`).replace(/[^A-Za-z0-9._-]/g, '_');
  return base.toLowerCase().endsWith('.csv') ? base : `${base}.csv`;
}

/**
 * Writes the CSV (with its byte-order mark, so Excel reads accents) to the cache as
 * a real .csv file and opens the share sheet with it. When the file cannot be shared
 * (no sharing on this device, or the file could not be written) it shares the text
 * instead, as before.
 */
export async function shareCsv(text: string, filename: string | null, kind: string) {
  const name = safeCsvName(filename, kind);
  try {
    if (await Sharing.isAvailableAsync()) {
      const file = new File(Paths.cache, name);
      file.create({ overwrite: true });
      await file.write(BOM + text);
      await Sharing.shareAsync(file.uri, {
        mimeType: CSV_MIME,
        UTI: CSV_UTI,
        dialogTitle: name,
      });
      return 'file' as const;
    }
  } catch {
    // Fall through to the text share below.
  }
  await Share.share({ title: name, message: text });
  return 'text' as const;
}

/** Shares text (an invite link) through the system share sheet. */
export async function shareText(message: string, title: string): Promise<void> {
  await Share.share({ title, message });
}
