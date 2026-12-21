import type { Job, JobInput, JobKind, JobStatus } from './schemas';

export type JobFormValues = {
  job_number: string;
  name: string;
  address: string;
  start_date: string;
  end_date: string;
  status: JobStatus;
  latitude: string;
  longitude: string;
  radius: string;
  site: string;
};

export type JobField = keyof JobFormValues;
export type JobFormErrors = Partial<Record<JobField, string>>;

export const EMPTY_JOB_FORM: JobFormValues = {
  job_number: '',
  name: '',
  address: '',
  start_date: '',
  end_date: '',
  status: 'planned',
  latitude: '',
  longitude: '',
  radius: '',
  site: '',
};

/**
 * Fields the form shows (docs/api/jobs.md, Q3). LeadHands may set the job
 * number only when creating, and never status or geofence.
 */
export function editableFields(mode: 'create' | 'edit', editsAllFields: boolean): JobField[] {
  if (editsAllFields) {
    return [
      'job_number',
      'name',
      'address',
      'start_date',
      'end_date',
      'status',
      'latitude',
      'longitude',
      'radius',
      'site',
    ];
  }
  const limited: JobField[] = ['name', 'address', 'start_date', 'end_date', 'site'];
  return mode === 'create' ? ['job_number', ...limited] : limited;
}

/**
 * What a create form adds to the body (ADR 012, Phase 2). Only roles that may send a field send it,
 * even as null: the server answers `field_not_editable` otherwise.
 * - `kind` needs `jobs.edit_any`; an internal job never has a client, so none is sent for it.
 * - `client_id` needs `jobs.set_client`; "No client yet" is an explicit null.
 */
export function createClientFields(
  choice: { kind: JobKind; clientId: number | null },
  allowed: { kind: boolean; client: boolean },
): Pick<JobInput, 'kind' | 'client_id'> {
  const extra: Pick<JobInput, 'kind' | 'client_id'> = {};
  if (allowed.kind) extra.kind = choice.kind;
  if (allowed.client && choice.kind === 'client') extra.client_id = choice.clientId;
  return extra;
}

export function formFromJob(job: Job): JobFormValues {
  return {
    job_number: job.job_number,
    name: job.name,
    address: job.address,
    start_date: job.start_date ?? '',
    end_date: job.end_date ?? '',
    status: job.status,
    latitude: job.geofence.latitude ?? '',
    longitude: job.geofence.longitude ?? '',
    radius: job.geofence.radius_meters?.toString() ?? '',
    site: job.site,
  };
}

const DATE = /^\d{4}-\d{2}-\d{2}$/;

function validDate(value: string): boolean {
  if (!DATE.test(value)) return false;
  const date = new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(date.getTime()) && date.toISOString().startsWith(value);
}

function coordinate(value: string, limit: number): number | null {
  if (!/^-?\d+(\.\d+)?$/.test(value.trim())) return null;
  const number = Number(value);
  return Math.abs(number) <= limit ? number : null;
}

/** Same coordinate form the API returns (six decimals). */
export function formatCoordinate(value: number): string {
  return value.toFixed(6);
}

/**
 * Validates the form and builds the request body. For edits, only fields that
 * changed from `initial` are sent. The server re-validates everything.
 */
export function validateJobForm(
  values: JobFormValues,
  fields: JobField[],
  initial?: JobFormValues,
): { input: JobInput; errors: JobFormErrors } {
  const errors: JobFormErrors = {};
  const has = (field: JobField) => fields.includes(field);
  const input: JobInput = {};

  if (has('job_number')) {
    if (!values.job_number.trim()) errors.job_number = 'Enter a job number.';
    input.job_number = values.job_number.trim();
  }
  if (has('name')) {
    if (!values.name.trim()) errors.name = 'Enter a name.';
    input.name = values.name.trim();
  }
  if (has('address')) input.address = values.address.trim();
  if (has('site')) {
    if (values.site.trim().length > 200) errors.site = 'The site can be at most 200 characters.';
    // A create sends the site only when one was typed; an edit diffs against the old value.
    if (initial || values.site.trim()) input.site = values.site.trim();
  }

  for (const field of ['start_date', 'end_date'] as const) {
    if (!has(field)) continue;
    const value = values[field].trim();
    if (value && !validDate(value)) errors[field] = 'Use the format YYYY-MM-DD.';
    input[field] = value || null;
  }
  if (input.start_date && input.end_date && !errors.end_date && input.end_date < input.start_date) {
    errors.end_date = 'The end date cannot be before the start date.';
  }

  if (has('status')) input.status = values.status;

  if (has('latitude') && has('longitude')) {
    const lat = values.latitude.trim();
    const lng = values.longitude.trim();
    if (!lat && !lng) {
      input.latitude = null;
      input.longitude = null;
    } else if (!lat || !lng) {
      errors[lat ? 'longitude' : 'latitude'] = 'Enter both latitude and longitude, or neither.';
    } else {
      const latitude = coordinate(lat, 90);
      const longitude = coordinate(lng, 180);
      if (latitude === null) errors.latitude = 'Latitude must be a number between -90 and 90.';
      if (longitude === null) errors.longitude = 'Longitude must be a number between -180 and 180.';
      if (latitude !== null && longitude !== null) {
        input.latitude = formatCoordinate(latitude);
        input.longitude = formatCoordinate(longitude);
      }
    }
  }
  if (has('radius')) {
    const radius = values.radius.trim();
    if (radius && (!/^\d+$/.test(radius) || Number(radius) < 1)) {
      errors.radius = 'The radius must be a whole number of metres, at least 1.';
    }
    input.geofence_radius_meters = radius ? Number(radius) : null;
  }

  if (initial) {
    const full = { ...input };
    const before = validateJobForm(initial, fields).input;
    if (has('site')) before.site = initial.site.trim(); // a create omits an empty site
    for (const key of Object.keys(input) as (keyof JobInput)[]) {
      if (input[key] === before[key]) delete input[key];
    }
    // Coordinates travel as a pair, so the server never sees half a location.
    if ('latitude' in input || 'longitude' in input) {
      input.latitude = full.latitude;
      input.longitude = full.longitude;
    }
  }
  return { input, errors };
}
