// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { AccountSettings, UserRow } from '../../core/services/user-admin.service';

export const USERS_URL = '/api/users/';
export const SETTINGS_URL = '/api/account-settings/';

/** The account settings of a new manager. */
export const NEW_SETTINGS: AccountSettings = { signup_enabled: false, signup_needs_approval: true, user_scene_limit_gb: null };

/** One account row as `GET /api/users/` answers it. */
export function userRow(over: Partial<UserRow> = {}): UserRow {
  return {
    id: 2, username: 'ana', email: '', role: 'user', state: 'active', may_send_unreal: false, second_step: false,
    created_at: '2026-12-01T10:00:00Z', last_login: null, project_count: 0, scene_bytes: 0, ...over,
  };
}
