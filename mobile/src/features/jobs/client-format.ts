import { JOB_KIND_LABELS, type JobClientChange, type JobKind } from './schemas';

type Described = { kind: JobKind; client: { name: string } | null };

/** "Acme Construction", "No client yet" or "Internal job": a job's client side, in words. */
export function describeClientSide(kind: JobKind, client: { name: string } | null): string {
  if (kind === 'internal') return JOB_KIND_LABELS.internal;
  return client ? client.name : 'No client yet';
}

/** "From X to Y" for the summary before saving. */
export function describeTransition(before: Described, after: Described): string {
  return `From ${describeClientSide(before.kind, before.client)} to ${describeClientSide(
    after.kind,
    after.client,
  )}`;
}

/** A history row as one line: "Acme → Beta Builders", with the kinds when they changed. */
export function describeChange(change: JobClientChange): string {
  const from = describeClientSide(change.old_kind, change.old_client);
  const to = describeClientSide(change.new_kind, change.new_client);
  const kinds =
    change.old_kind === change.new_kind
      ? ''
      : ` (${JOB_KIND_LABELS[change.old_kind]} → ${JOB_KIND_LABELS[change.new_kind]})`;
  return `${from} → ${to}${kinds}`;
}
