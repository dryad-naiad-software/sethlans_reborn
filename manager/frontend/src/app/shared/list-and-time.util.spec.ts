// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { keepOrder } from './keep-order.util';
import { shortTime, spanText } from './time-text.util';

describe('keepOrder (#863)', () => {
  const rows = (ids: string) => [...ids].map(id => ({ id }));
  const cases: [string, string, string, string][] = [
    ['the first answer keeps the order of the server', '', 'cab', 'cab'],
    ['shown rows keep their places when their activity changes', 'abc', 'cba', 'abc'],
    ['a new row above all goes on top', 'abc', 'xcab', 'xabc'],
    ['more rows go to the end', 'abc', 'bacde', 'abcde'],
    ['a row that is gone goes', 'abc', 'ca', 'ac'],
  ];
  for (const [what, shown, fresh, expected] of cases) {
    it(`#863: ${what}`, () => {
      expect(keepOrder(rows(shown), rows(fresh)).map(row => row.id).join('')).toBe(expected);
    });
  }
});

describe('Times and spans (#863)', () => {
  const now = new Date(2026, 0, 1, 14, 0);

  it('#863: says a moment as short as it can', () => {
    expect(shortTime(new Date(2026, 0, 1, 9, 5).toISOString(), now)).toBe('09:05');
    expect(shortTime(new Date(2025, 11, 31, 23, 59).toISOString(), now)).toBe('yesterday');
    expect(shortTime(new Date(2025, 11, 12).toISOString(), now)).toBe('Dec 12, 2025');
    expect([shortTime(null, now), shortTime('no time', now)]).toEqual(['', '']);
  });

  it('#863: rounds a span', () => {
    expect([10, 2400, 3600, 4800, 50_000, 260_000].map(spanText))
      .toEqual(['1 min', '40 min', '1 h', '1 h 20 min', '14 h', '3 days']);
  });
});
