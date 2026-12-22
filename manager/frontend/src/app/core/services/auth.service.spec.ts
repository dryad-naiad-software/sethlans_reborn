// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { AuthService, UserInfo } from './auth.service';

describe('AuthService role getters (UR-WEB-6)', () => {
  let auth: AuthService;
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({ providers: [provideHttpClient(), provideHttpClientTesting()] });
    auth = TestBed.inject(AuthService);
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  /** The real path: `auth/user/` fills the user the getters read. */
  function load(user: Partial<UserInfo>): void {
    auth.getCurrentUser().subscribe();
    http.expectOne('/api/auth/user/').flush({
      username: 'u', is_admin: false, may_send_unreal: false, must_change_password: false, ...user,
    });
  }

  it('UR-WEB-6: no user is neither admin nor allowed Unreal', () => {
    expect(auth.isAdmin).toBeFalse();
    expect(auth.canSendUnreal).toBeFalse();
  });

  it('UR-WEB-6: an admin without the tick is admin and may send Unreal', () => {
    load({ is_admin: true, may_send_unreal: false });
    expect(auth.isAdmin).toBeTrue();
    expect(auth.canSendUnreal).toBeTrue();
  });

  it('UR-WEB-6: a person may send Unreal only with the tick', () => {
    load({ may_send_unreal: true });
    expect(auth.isAdmin).toBeFalse();
    expect(auth.canSendUnreal).toBeTrue();
    load({ may_send_unreal: false });
    expect(auth.canSendUnreal).toBeFalse();
  });

  it('UR-WEB-6: signing out clears both', () => {
    load({ is_admin: true });
    auth.setUnauthenticated();
    expect(auth.isAdmin).toBeFalse();
    expect(auth.canSendUnreal).toBeFalse();
  });
});
