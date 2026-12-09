import {
  dateChoices,
  formatAfter,
  formatTorontoTime,
  kindsFor,
  nextDay,
  reasonHint,
  reasonProblem,
  torontoOffsetMinutes,
  torontoParts,
  torontoToIso,
} from './time-input';

describe('torontoToIso: company time, with the right offset for the date', () => {
  it.each([
    ['a winter date (EST)', '2026-11-24', 16, 0, '2026-11-24T16:00:00-05:00'],
    ['a summer date (EDT)', '2026-07-15', 9, 30, '2026-07-15T09:30:00-04:00'],
    ['midnight', '2026-11-24', 0, 0, '2026-11-24T00:00:00-05:00'],
    ['the last minute of the day', '2026-11-24', 23, 59, '2026-11-24T23:59:00-05:00'],
  ])('%s', (_name, date, hour, minute, iso) => {
    expect(torontoToIso(date, hour, minute)).toEqual({ iso });
  });

  describe('the spring change, 2026-03-08 (02:00 jumps to 03:00)', () => {
    it('keeps winter time before the change and summer time after it', () => {
      expect(torontoToIso('2026-03-08', 1, 30)).toEqual({ iso: '2026-03-08T01:30:00-05:00' });
      expect(torontoToIso('2026-03-08', 3, 0)).toEqual({ iso: '2026-03-08T03:00:00-04:00' });
      expect(torontoToIso('2026-03-08', 23, 0)).toEqual({ iso: '2026-03-08T23:00:00-04:00' });
    });

    it('refuses a time that does not exist', () => {
      for (const minute of [0, 30, 59]) {
        expect(torontoToIso('2026-03-08', 2, minute)).toEqual({
          error: 'That time does not exist on this date because the clocks change.',
        });
      }
    });

    it('is one hour of real time across the change', () => {
      const before = torontoToIso('2026-03-08', 1, 59) as { iso: string };
      const after = torontoToIso('2026-03-08', 3, 0) as { iso: string };
      expect(Date.parse(after.iso) - Date.parse(before.iso)).toBe(60_000);
    });
  });

  describe('the autumn change, 2026-11-01 (02:00 falls back to 01:00)', () => {
    it('uses summer time before 01:00 and winter time from 02:00', () => {
      expect(torontoToIso('2026-11-01', 0, 30)).toEqual({ iso: '2026-11-01T00:30:00-04:00' });
      expect(torontoToIso('2026-11-01', 2, 0)).toEqual({ iso: '2026-11-01T02:00:00-05:00' });
      expect(torontoToIso('2026-11-01', 12, 0)).toEqual({ iso: '2026-11-01T12:00:00-05:00' });
    });

    it('takes the first of the two 01:30s (still summer time)', () => {
      expect(torontoToIso('2026-11-01', 1, 30)).toEqual({ iso: '2026-11-01T01:30:00-04:00' });
    });
  });

  it.each([
    [24, 0],
    [8, 60],
    [-1, 0],
    [8, -5],
    [Number.NaN, 0],
    [8.5, 0],
  ])('refuses %p:%p', (hour, minute) => {
    expect('error' in torontoToIso('2026-11-24', hour, minute)).toBe(true);
  });

  it('refuses a malformed date', () => {
    expect('error' in torontoToIso('24/11/2026', 8, 0)).toBe(true);
  });

  it('round-trips through the Toronto parts, whatever the phone timezone', () => {
    for (const [date, hour, minute] of [
      ['2026-11-24', 16, 5],
      ['2026-07-15', 9, 30],
      ['2026-03-08', 3, 30],
      ['2026-11-01', 12, 0],
    ] as const) {
      const { iso } = torontoToIso(date, hour, minute) as { iso: string };
      expect(torontoParts(iso)).toEqual({ date, hour, minute });
    }
  });
});

it('knows Toronto’s offset in winter and summer', () => {
  expect(torontoOffsetMinutes(Date.parse('2026-01-15T12:00:00Z'))).toBe(-300);
  expect(torontoOffsetMinutes(Date.parse('2026-07-15T12:00:00Z'))).toBe(-240);
});

it('shows times in 24-hour Toronto time', () => {
  expect(formatTorontoTime('2026-11-24T21:00:00Z')).toBe('Nov 24, 16:00');
  expect(formatTorontoTime('2026-07-15T13:30:00Z')).toBe('Jul 15, 09:30');
});

describe('the date choice', () => {
  it('is fixed to the work date for a clock-in', () => {
    expect(dateChoices('clock_in', '2026-11-24')).toEqual(['2026-11-24']);
  });

  it.each(['clock_out', 'close_open_session'] as const)(
    'is the work date or the next day for %s (overnight work)',
    (kind) => {
      expect(dateChoices(kind, '2026-11-24')).toEqual(['2026-11-24', '2026-11-25']);
    },
  );

  it('crosses month and year ends', () => {
    expect(nextDay('2026-11-30')).toBe('2026-12-01');
    expect(nextDay('2026-12-31')).toBe('2027-01-01');
  });
});

describe('the kinds offered', () => {
  it('are the ones valid for an open session', () => {
    expect(kindsFor('open')).toEqual(['close_open_session', 'clock_in']);
  });

  it('are the ones valid for a closed session', () => {
    expect(kindsFor('closed')).toEqual(['clock_out', 'clock_in']);
  });
});

describe('the reason', () => {
  it.each(['', 'short', '         x         ', 'nine char'])('%p is too short', (reason) => {
    expect(reasonProblem(reason)).toBe('Give a reason of at least 10 characters.');
  });

  it('accepts ten trimmed characters', () => {
    expect(reasonProblem('  ten chars!  ')).toBeNull();
  });

  it('counts live, and says how many more are needed', () => {
    expect(reasonHint('')).toBe('0 of 10 characters (at least 10 more)');
    expect(reasonHint('  forgot ')).toBe('6 of 10 characters (at least 4 more)');
    expect(reasonHint('forgot to clock out')).toBe('19 characters');
  });
});

describe('how late a request came', () => {
  it.each([
    [null, null],
    [5, 'Moments after'],
    [60, '1 minute after'],
    [45 * 60, '45 minutes after'],
    [3600, '1 hour after'],
    [5 * 3600 + 10, '5 hours after'],
    [86400, '1 day after'],
    [3 * 86400 + 100, '3 days after'],
  ])('%p → %p', (seconds, text) => {
    expect(formatAfter(seconds)).toBe(text);
  });
});
