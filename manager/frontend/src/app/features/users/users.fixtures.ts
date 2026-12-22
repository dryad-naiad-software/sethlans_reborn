// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { UserRow } from '../../core/services/user-admin.service';

export const USERS_URL = '/api/users/';
export const SETTINGS_URL = '/api/account-settings/';

/** One account row as `GET /api/users/` answers it. */
export function userRow(over: Partial<UserRow> = {}): UserRow {
  return {
    id: 2, username: 'ana', email: '', role: 'user', state: 'active', may_send_unreal: false,
    created_at: '2026-12-01T10:00:00Z', last_login: null, project_count: 0, scene_bytes: 0, ...over,
  };
}
