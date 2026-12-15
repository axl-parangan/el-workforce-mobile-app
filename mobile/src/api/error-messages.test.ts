import { describeError } from './error-messages';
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
