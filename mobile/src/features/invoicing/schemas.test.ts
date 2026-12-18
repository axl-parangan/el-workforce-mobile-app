import {
  creditResultSchema,
  invoiceDetailSchema,
  periodBillingSchema,
  periodsSchema,
} from './schemas';
import {
  blocker,
  draftSummary,
  figures,
  invoice,
  issued,
  period,
  row,
} from '@/test-utils/invoicing';

describe('every invoice payload shape parses', () => {
  it('a draft with blockers and a stale state', () => {
    const parsed = invoiceDetailSchema.parse(
      invoice({
        state: 'stale',
        state_reasons: ['signoff_replaced'],
        can_issue: false,
        blockers: [
          blocker(),
          blocker({ code: 'group_unsigned', job_number: 'J-101', client_manager: null }),
          blocker({ code: 'draft_stale', reasons: ['signoff_replaced'] }),
        ],
      }),
    );
    expect(parsed.blockers.map((b) => b.code)).toEqual([
      'payroll_not_approved',
      'group_unsigned',
      'draft_stale',
    ]);
    expect(parsed.number).toBeNull();
  });

  it('an issued invoice, and an issued one that differs', () => {
    expect(invoiceDetailSchema.parse(issued()).number).toBe('INV-2026-0001');
    const differs = invoiceDetailSchema.parse(
      issued({ differs: true, differs_reasons: ['payroll_reopened', 'hours_changed'] }),
    );
    expect(differs.differs_reasons).toEqual(['payroll_reopened', 'hours_changed']);
  });

  it('a credited original and its credit note', () => {
    const original = invoiceDetailSchema.parse(
      issued({
        status: 'credited',
        credited_by: { id: 52, number: 'CRN-2026-0001', reason: 'Wrong manager.' },
      }),
    );
    expect(original.credited_by?.number).toBe('CRN-2026-0001');
    const note = invoiceDetailSchema.parse(
      issued({
        id: 52,
        kind: 'credit_note',
        number: 'CRN-2026-0001',
        credits: { id: 41, number: 'INV-2026-0001' },
        credit_reason: 'Wrong manager.',
        total: figures({ total_hours: '-8.50', work_hours: '-8.00' }),
      }),
    );
    expect(note.credits?.number).toBe('INV-2026-0001');
    expect(note.total.total_hours).toBe('-8.50');
  });

  it('a null Client Manager (a client that does not use them)', () => {
    expect(invoiceDetailSchema.parse(invoice({ client_manager: null })).client_manager).toBeNull();
  });

  it('an older server without the credit, differs and corrected fields', () => {
    const old: Record<string, unknown> = { ...invoice() };
    for (const key of ['credited_by', 'credits', 'credit_reason', 'differs', 'differs_reasons']) {
      delete old[key];
    }
    old.jobs = [
      {
        ...invoice().jobs[0],
        lines: invoice().jobs[0]!.lines.map(({ corrected: _c, ...rest }) => rest),
      },
    ];
    const parsed = invoiceDetailSchema.parse(old);
    expect(parsed.differs).toBe(false);
    expect(parsed.jobs[0]!.lines[0]!.corrected).toBe(false);
  });

  it('keeps the server’s hours strings and never invents numbers', () => {
    const parsed = invoiceDetailSchema.parse(invoice());
    expect(parsed.total.total_hours).toBe('8.50');
    expect(typeof parsed.jobs[0]!.totals.total_hours).toBe('string');
  });
});

describe('periods and the period view', () => {
  it('parses the periods list', () => {
    const parsed = periodsSchema.parse({
      today: '2026-12-09',
      results: [
        {
          available: true,
          period_start: '2026-11-22',
          period_end: '2026-12-05',
          is_current: false,
          has_ended: true,
          run: { id: 5, status: 'approved' },
          invoices: { draft: 1, issued: 2 },
        },
      ],
    });
    expect(parsed.results[0]!.invoices).toEqual({ draft: 1, issued: 2 });
  });

  it('parses rows of every invoice state and the unbillable groups', () => {
    const parsed = periodBillingSchema.parse(
      period({
        rows: [
          row(),
          row({ invoice_state: 'draft', invoice: draftSummary() }),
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
          row({
            client_manager: null,
            client: { id: 4, name: 'Plain Co', uses_client_managers: false },
          }),
        ],
        unbillable: [
          {
            job_id: 8,
            job_number: 'J-8',
            client_name: 'Acme Construction',
            client_manager: null,
            state: 'missing',
            reasons: [],
            session_count: 1,
            totals: figures(),
            reason: 'no_client_manager',
            fix: 'Correct the sessions’ Client Manager, then sign the groups off again.',
          },
        ],
      }),
    );
    expect(parsed.rows).toHaveLength(4);
    expect(parsed.unbillable[0]!.reason).toBe('no_client_manager');
  });

  it('parses a credit result with a new draft, and with a refused one', () => {
    const base = {
      credit_note: issued({ kind: 'credit_note', number: 'CRN-2026-0001' }),
      credited: issued(),
    };
    expect(creditResultSchema.parse({ ...base, draft: invoice(), refusal: null }).draft?.id).toBe(
      41,
    );
    const refused = creditResultSchema.parse({
      ...base,
      draft: null,
      refusal: { code: 'invoice_nothing_to_bill', message: 'No hours.' },
    });
    expect(refused.draft).toBeNull();
    expect(refused.refusal?.code).toBe('invoice_nothing_to_bill');
  });
});
