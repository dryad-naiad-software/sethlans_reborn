// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { SupportedVersion } from '../../core/services/supported-version.service';

/** One Blender version as `GET /api/supported-versions/` answers it. */
export function versionRow(over: Partial<SupportedVersion> = {}): SupportedVersion {
  const series = over.series ?? '4.5';
  const [major, minor] = series.split('.').map(Number);
  return {
    id: 1, series, major, minor, resolved_version: `${series}.3`, is_default: false,
    added_at: '2026-12-01T10:00:00Z', last_patch_check: null, ...over,
  };
}
