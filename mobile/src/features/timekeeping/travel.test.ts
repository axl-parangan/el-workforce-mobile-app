import { formatTravel, isValidTravel, parseTravelMinutes, TRAVEL_PRESETS } from './travel';

it('offers the approved presets, all valid, starting with None', () => {
  expect(TRAVEL_PRESETS.map((p) => [p.minutes, p.label])).toEqual([
    [0, 'None'],
    [15, '15 min'],
    [30, '30 min'],
    [45, '45 min'],
    [60, '1 h'],
    [90, '1 h 30'],
    [120, '2 h'],
  ]);
  expect(TRAVEL_PRESETS.every((p) => isValidTravel(p.minutes))).toBe(true);
});

it.each([
  ['0', { minutes: 0 }],
  ['135', { minutes: 135 }],
  [' 480 ', { minutes: 480 }],
  ['485', { error: 'Travel can be at most 8 hours (480 min).' }],
  ['37', { error: 'Use steps of 5 minutes.' }],
  ['', { error: 'Enter the minutes as a whole number.' }],
  ['-5', { error: 'Enter the minutes as a whole number.' }],
  ['1.5', { error: 'Enter the minutes as a whole number.' }],
])('parses Other %p', (text, expected) => {
  expect(parseTravelMinutes(text)).toEqual(expected);
});

it('matches the server range', () => {
  expect([0, 5, 480].every(isValidTravel)).toBe(true);
  expect([-5, 3, 485, 2.5].some(isValidTravel)).toBe(false);
});

it('formats durations', () => {
  expect([0, 5, 45, 60, 90, 125].map(formatTravel)).toEqual([
    'None',
    '5 min',
    '45 min',
    '1 h',
    '1 h 30',
    '2 h 05',
  ]);
});
