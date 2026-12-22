// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { UserInfo } from './auth.service';

export const ADMIN_USER: UserInfo = {
  username: 'admin', is_admin: true, may_send_unreal: false, must_change_password: false,
};

export const PERSON_USER: UserInfo = {
  username: 'person', is_admin: false, may_send_unreal: false, must_change_password: false,
};

/** A stand-in for `AuthService` whose user a spec can change; mirrors its role getters. */
export class AuthStub {
  constructor(public user: UserInfo | null = ADMIN_USER) {}

  get isAdmin(): boolean { return this.user?.is_admin ?? false; }

  get canSendUnreal(): boolean {
    return !!this.user && (this.user.is_admin || this.user.may_send_unreal);
  }
}
