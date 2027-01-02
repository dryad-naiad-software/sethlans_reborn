// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { paperCodesLeft } from './phone-code-text.util';
import { darkBars } from './qr-picture.component';

describe('paperCodesLeft', () => {
  const cases: [number, string, boolean][] = [
    [4, '4 paper codes left.', false],
    [3, 'Only 3 paper codes left. Make new ones.', true],
    [1, 'Only 1 paper code left. Make new ones.', true],
    [0, 'No paper codes left. Make new ones.', true],
  ];
  for (const [left, text, few] of cases) {
    it(`${left}: "${text}"`, () => expect(paperCodesLeft(left)).toEqual({ text, few }));
  }
});

describe('darkBars: the squares of the picture to scan', () => {
  it('draws each run of dark squares once, moved in by the light border of 4', () => {
    expect(darkBars(['1101', '0000', '0010'])).toEqual([
      { x: 4, y: 4, width: 2 }, { x: 7, y: 4, width: 1 }, { x: 6, y: 6, width: 1 },
    ]);
  });
});
