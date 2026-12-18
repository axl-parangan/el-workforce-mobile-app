import { describeError, describeReissueRefusal } from './error-messages';
import { ApiError } from './errors';

const CODES = [
  'correction_already_pending',
  'correction_not_pending',
  'cannot_correct_own_session',
  'correction_not_requester',
  'correction_kind_invalid',
  'correction_time_in_future',
  'correction_out_of_order',
  'correction_changes_work_date',
  'correction_overlaps_session',
  'correction_too_long',
  'correction_no_change',
  'correction_travel_not_allowed',
  'session_overlaps_session',
];

it.each(CODES)('explains %s in plain language', (code) => {
  const message = describeError(new ApiError(409, code, 'raw server text'));
  expect(message).not.toBe('raw server text');
  expect(message).not.toContain(code);
  expect(message.length).toBeGreaterThan(15);
});

it('points the old "too old" refusal at the real action', () => {
  expect(describeError(new ApiError(409, 'admin_entry_not_current', 'x'))).toMatch(
    /Request correction/,
  );
});

it('explains the reversed-rejection refusal and the updated correction messages', () => {
  expect(describeError(new ApiError(409, 'session_overlaps_session', 'x'))).toMatch(/paid twice/);
  expect(describeError(new ApiError(400, 'correction_no_change', 'x'))).toMatch(/travel time/);
  expect(describeError(new ApiError(400, 'correction_travel_not_allowed', 'x'))).toMatch(
    /clock-out/,
  );
});

it('explains the Client Manager correction refusals', () => {
  expect(describeError(new ApiError(400, 'correction_client_manager_invalid', 'x'))).toMatch(
    /not active for this job’s client any more/,
  );
  expect(
    describeError(
      new ApiError(409, 'correction_already_pending', 'x', {
        blocked_by: 'client_manager_correction',
      }),
    ),
  ).toMatch(/Client Manager change for this session is already waiting/);
  expect(describeError(new ApiError(400, 'correction_no_change', 'x'))).toMatch(/Client Manager/);
});

it('lists the sessions that blocked a crew-wide correction', () => {
  const error = new ApiError(409, 'correction_batch_blocked', 'x', {
    blocked: [
      { session_id: 1, employee: { id: 1, name: 'Ana' }, code: 'cannot_correct_own_session' },
    ],
  });
  expect(describeError(error)).toBe('Nothing was changed. Blocked: Ana (your own session).');
});

it('explains what an issued invoice locks (ADR 015)', () => {
  expect(describeError(new ApiError(409, 'correction_invoice_locked', 'x'))).toBe(
    'This session is on an issued invoice, so its Client Manager can’t be changed. An Admin must credit the invoice first.',
  );
  expect(describeError(new ApiError(409, 'job_has_issued_invoice', 'x'))).toBe(
    'This job is on an issued invoice, so its client can’t be changed.',
  );
});

it('gives the reason of an invoice-locked session in a crew-wide correction', () => {
  const error = new ApiError(409, 'correction_batch_blocked', 'x', {
    blocked: [
      { session_id: 1, employee: { id: 1, name: 'Ana' }, code: 'correction_invoice_locked' },
      { session_id: 2, employee: { id: 2, name: 'Bo' }, code: 'correction_already_pending' },
    ],
  });
  expect(describeError(error)).toBe(
    'Nothing was changed. Blocked: Ana (it is on an issued invoice, or the move is onto one); Bo (a Client Manager change is already waiting).',
  );
});

it('explains crediting refusals in plain language', () => {
  expect(describeError(new ApiError(409, 'invoice_not_issued', 'x'))).toBe(
    'Only an issued invoice can be credited. Refresh to see its current state.',
  );
  expect(describeError(new ApiError(409, 'invoice_already_credited', 'x'))).toBe(
    'This invoice has already been credited. Refresh to see its credit note.',
  );
});

it('says the credit stands when the reissue draft was refused, and shows the refusal message', () => {
  expect(describeReissueRefusal(null)).toBeNull();
  expect(
    describeReissueRefusal({
      code: 'invoice_nothing_to_bill',
      message: 'This Client Manager has no hours in this pay period.',
    }),
  ).toBe(
    'The invoice was credited, but a new draft could not be made: This Client Manager has no hours in this pay period.',
  );
  expect(describeReissueRefusal({ code: 'invoice_no_client_manager' })).toMatch(
    /^The invoice was credited, but a new draft could not be made: /,
  );
});
