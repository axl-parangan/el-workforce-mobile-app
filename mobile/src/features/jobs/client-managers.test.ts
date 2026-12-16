import { assignmentSchema, jobSchema } from './schemas';
import { clientManagersToAsk } from './client-managers';
import { makeAssignment, makeJob } from '@/test-utils/fixtures';

const acme = { id: 3, name: 'Acme', uses_client_managers: true };
const jane = { id: 9, name: 'Jane Smith' };

describe('which jobs ask the Client Manager question', () => {
  it('asks when the client uses Client Managers and has an active one', () => {
    expect(clientManagersToAsk({ client: acme, client_managers: [jane] })).toEqual([jane]);
  });

  it.each([
    [
      'a client that does not use Client Managers',
      { client: { ...acme, uses_client_managers: false }, client_managers: [jane] },
    ],
    ['a client with no active Client Manager', { client: acme, client_managers: [] }],
    ['a job without a client (internal or pending)', { client: null, client_managers: [] }],
    ['a cached job from an older app version', {}],
    ['a cached job with a client but no manager list', { client: acme }],
    ['nothing', undefined],
  ])('asks nothing for %s', (_name, job) => {
    expect(clientManagersToAsk(job)).toEqual([]);
  });
});

describe('the cache keeps the client and its active Client Managers', () => {
  const server = {
    id: 31,
    job: {
      id: 12,
      job_number: 'J-100',
      name: 'Warehouse',
      client: acme,
      client_managers: [jane, { id: 10, name: 'Will Moodie' }],
    },
    employee: { id: 5, name: 'Ana', employee_number: null, has_account: true },
    status: 'active',
    start_date: null,
    end_date: null,
    is_lead_hand: false,
    assigned_at: '2026-11-01T08:00:00-04:00',
    assigned_by: null,
    updated_at: '2026-11-01T08:00:00-04:00',
  };

  it('parses an assignment with the client and names', () => {
    const parsed = assignmentSchema.parse(server);
    expect(parsed.job.client).toEqual(acme);
    expect(parsed.job.client_managers).toEqual([jane, { id: 10, name: 'Will Moodie' }]);
  });

  it('never keeps an email or a phone number', () => {
    const leaky = {
      ...server,
      job: {
        ...server.job,
        client_managers: [{ ...jane, email: 'jane@acme.test', phone: '555-0100' }],
      },
    };
    const text = JSON.stringify(assignmentSchema.parse(leaky));
    expect(text).not.toContain('jane@acme.test');
    expect(text).not.toContain('555-0100');
  });

  it('still parses an old cache entry or an older server (no client fields)', () => {
    const old = { ...server, job: { id: 12, job_number: 'J-100', name: 'Warehouse' } };
    const parsed = assignmentSchema.parse(old);
    expect(parsed.job.client).toBeUndefined();
    expect(clientManagersToAsk(parsed.job)).toEqual([]);
  });

  it('treats a malformed client block as no question rather than an error', () => {
    const parsed = assignmentSchema.parse({ ...server, job: { ...server.job, client: 'nope' } });
    expect(clientManagersToAsk(parsed.job)).toEqual([]);
  });

  it('keeps the client on a job too', () => {
    const job = makeJob({ id: 12 });
    const parsed = jobSchema.parse({ ...job, client: acme, client_managers: [jane] });
    expect(clientManagersToAsk(parsed)).toEqual([jane]);
    expect(makeAssignment(12).job.id).toBe(12);
  });
});
