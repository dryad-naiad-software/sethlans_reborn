// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

/**
 * Whether a Blender version has the Cycles feature set (#244).
 *
 * Blender 5.0 removed Cycles' "feature set" setting, so the form for a new
 * render only offers it on Blender below 5.0.
 *
 * The rule mirrors the manager's (`blender_version_tuple` and
 * `blender_has_cycles_feature_set` in
 * `manager/workers/serializers/validation_utils.py`): the decision is made
 * from the version's series, and a version that cannot be parsed counts as
 * still having the feature set, so nothing is hidden on a guess.
 */

/** First Blender `[major, minor]` without the Cycles feature set setting. */
const FEATURE_SET_REMOVED_IN: readonly [number, number] = [5, 0];

/**
 * The manager's version pattern: `major.minor` with an optional patch,
 * surrounding whitespace allowed. A bare major such as `5` does not match.
 */
const VERSION_PATTERN = /^\s*(\d+)\.(\d+)(?:\.\d+)?\s*$/;

/**
 * True when a Blender version still has Cycles' feature set setting.
 *
 * Accepts a series (`4.5`) or a full version (`4.5.16`). Below 5.0 is true,
 * 5.0 and later is false. Anything the manager cannot parse (null,
 * undefined, empty, a bare major such as `5`, or other text) is true, the
 * same answer the manager gives.
 */
export function blenderHasFeatureSet(version: string | null | undefined): boolean {
  const match = typeof version === 'string' ? VERSION_PATTERN.exec(version) : null;
  if (!match) return true;
  const major = Number(match[1]);
  const minor = Number(match[2]);
  const [removedMajor, removedMinor] = FEATURE_SET_REMOVED_IN;
  return major < removedMajor || (major === removedMajor && minor < removedMinor);
}
