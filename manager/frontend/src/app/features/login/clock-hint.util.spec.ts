// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { clockHint } from './clock-hint.util';

describe('clockHint: two clocks that differ may be why a phone code is refused', () => {
  const cases: [number, string][] = [
    [61, '1 minute'], [-240, '4 minutes'], [3598, '1 hour'], [7210, '2 hours'], [-172_800, '2 days'],
  ];
  for (const [seconds, words] of cases) {
    it(`${seconds} seconds apart is "about ${words}"`, () => {
      expect(clockHint(seconds))
        .toBe(`The clocks of this computer and the manager differ by about ${words}; that may be why.`);
    });
  }

  it('says nothing for a minute or less', () => {
    expect([clockHint(60), clockHint(-60)]).toEqual(['', '']);
  });
});
