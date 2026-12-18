import { describeError } from '@/api/error-messages';
import { ApiError } from '@/api/errors';
import { blocker, draftSummary, row } from '@/test-utils/invoicing';

import {
  blockerSummary,
  describeBlocker,
  describeDiffers,
  describeInvoicingError,
  rowBadge,
} from './format';

describe('the badge of a period row', () => {
  it.each([
    [row(), 'No invoice'],
    [row({ invoice_state: 'draft', invoice: draftSummary() }), 'Draft (ready)'],
    [
      row({
        invoice_state: 'draft',
        invoice: draftSummary(),
        blockers: [blocker({ run_status: 'draft' })],
      }),
      'Draft (blocked)',
    ],
    [
      row({
        invoice_state: 'draft',
        invoice: draftSummary({ state: 'stale', state_reasons: ['group_removed'] }),
        blockers: [blocker({ code: 'draft_stale', reasons: ['group_removed'] })],
      }),
      'Draft (out of date)',
    ],
    [
      row({
        invoice_state: 'issued',
        invoice: draftSummary({ status: 'issued', number: 'INV-2026-0001', state: null }),
      }),
      'Issued INV-2026-0001',
    ],
    [
      row({
        invoice_state: 'issued',
        invoice: draftSummary({
          status: 'issued',
          number: 'INV-2026-0001',
          state: null,
          differs: true,
          differs_reasons: ['payroll_reopened'],
        }),
      }),
      'Issued: differs from current hours',
    ],
  ])('is %#', (r, label) => {
    expect(rowBadge(r).label).toBe(label);
  });
});

describe('plain words', () => {
  it('describes every blocker', () => {
    expect(describeBlocker(blocker())).toMatch(/no run yet/);
    expect(describeBlocker(blocker({ run_status: 'draft' }))).toMatch(
      /is draft; it must be approved/,
    );
    expect(
      describeBlocker(
        blocker({ code: 'group_unsigned', job_number: 'J-100', client_manager: null }),
      ),
    ).toBe('J-100 · No Client Manager is not signed off.');
    expect(
      describeBlocker(
        blocker({
          code: 'group_stale',
          job_number: 'J-100',
          client_manager: { id: 9, name: 'Jane Smith' },
          reasons: ['sessions_removed'],
        }),
      ),
    ).toBe('J-100 · Jane Smith changed since it was signed off (a session was removed).');
    expect(
      describeBlocker(blocker({ code: 'draft_stale', reasons: ['signoff_replaced'] })),
    ).toMatch(/out of date \(a sign-off was signed again\)\. Refresh it\./);
  });

  it('summarises blockers in one line', () => {
    expect(blockerSummary([])).toBe('Nothing blocks it.');
    expect(
      blockerSummary([
        blocker({ run_status: 'draft' }),
        blocker({ code: 'group_unsigned' }),
        blocker({ code: 'group_unsigned' }),
        blocker({ code: 'group_stale' }),
        blocker({ code: 'draft_stale' }),
      ]),
    ).toBe('Payroll draft · 2 not signed off · 1 changed since sign-off · Draft out of date');
    expect(blockerSummary([blocker()])).toBe('No payroll run');
  });

  it('describes why an issued invoice differs', () => {
    expect(describeDiffers(['payroll_reopened', 'group_added'])).toBe(
      'the payroll run was reopened; a group of this manager is not on the invoice',
    );
  });
});

describe('every invoicing error code has a plain message', () => {
  it.each([
    ['invoice_no_client_manager', /uses Client Managers/],
    ['invoice_manager_invalid', /does not belong to this client/],
    ['invoice_nothing_to_bill', /nothing to invoice/],
    ['invoice_exists', /already exists/],
    ['invoice_not_draft', /Only a draft invoice/],
    ['invoice_payroll_not_approved', /must be approved/],
    ['invoice_blocked', /not signed off/],
    ['invoice_draft_stale', /Refresh it first/],
    ['invoice_session_already_billed', /already on another issued invoice/],
    ['invoice_not_issued', /Only an issued invoice can be credited/],
    ['invoice_already_credited', /already been credited/],
    ['payroll_period_before_start', /starts later than this period/],
    ['correction_invoice_locked', /issued invoice/],
    ['job_has_issued_invoice', /issued invoice/],
  ])('%s', (code, message) => {
    const error = new ApiError(409, code, 'raw');
    expect(describeError(error)).toMatch(message);
    expect(describeInvoicingError(error)).toMatch(message);
  });

  it('names the existing invoice when the server does', () => {
    const error = new ApiError(409, 'invoice_exists', 'raw', { number: 'INV-2026-0003' });
    expect(describeInvoicingError(error)).toMatch(/\(INV-2026-0003\)/);
  });
});
