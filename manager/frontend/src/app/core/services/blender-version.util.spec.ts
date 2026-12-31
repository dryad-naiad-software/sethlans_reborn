// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { blenderHasFeatureSet } from './blender-version.util';

/** #244: as the manager, a version below 5.0 has the Cycles feature set, and so has one that cannot be read. */
describe('blender-version.util', () => {
  describe('blenderHasFeatureSet', () => {
    for (const version of ['4.5.16', '4.5', '4.1', ' 4.2 ', '0.9', '4.99.1']) {
      it(`should return true for Blender ${JSON.stringify(version)} (below 5.0)`, () => {
        expect(blenderHasFeatureSet(version)).toBeTrue();
      });
    }

    for (const version of ['5.0', '5.0.1', '5.2.2', ' 5.0 ', '6.0', '10.1']) {
      it(`should return false for Blender ${JSON.stringify(version)} (5.0 or later)`, () => {
        expect(blenderHasFeatureSet(version)).toBeFalse();
      });
    }

    const unparseable = [
      '', '   ', 'abc', '4.x', 'v4.2', '4.5-beta', '4', '5', '5.0.1.1', '5.', '.5',
    ];
    for (const version of unparseable) {
      it(`should count the unparseable ${JSON.stringify(version)} as having it`, () => {
        expect(blenderHasFeatureSet(version)).toBeTrue();
      });
    }

    it('should count null as having it', () => {
      expect(blenderHasFeatureSet(null)).toBeTrue();
    });

    it('should count undefined as having it', () => {
      expect(blenderHasFeatureSet(undefined)).toBeTrue();
    });
  });
});
