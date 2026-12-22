// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component } from '@angular/core';
import { TestBed, fakeAsync, flush } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';
import { BehaviorSubject, of, throwError } from 'rxjs';
import { authChildGuard, authGuard } from './auth.guard';
import { AuthService, UserInfo } from '../services/auth.service';
import { accountReturnTree, accountUrlTree } from '../services/account-redirect.util';

@Component({ template: '' })
class BlankComponent {}

function user(over: Partial<UserInfo> = {}): UserInfo {
  return { username: 'ana', is_admin: false, may_send_unreal: false, must_change_password: false, ...over };
}

describe('authGuard and the password-change flag (UR-WEB-4)', () => {
  let router: Router;
  let auth: { user: UserInfo | null; isAuthenticated$: BehaviorSubject<boolean>; getCurrentUser: jasmine.Spy };

  beforeEach(() => {
    auth = { user: null, isAuthenticated$: new BehaviorSubject<boolean>(false), getCurrentUser: jasmine.createSpy() };
    TestBed.configureTestingModule({
      providers: [
        provideRouter([
          { path: 'login', component: BlankComponent },
          { path: 'account', component: BlankComponent, canActivate: [authGuard] },
          {
            path: '', component: BlankComponent, canActivateChild: [authChildGuard],
            children: [{ path: 'projects', component: BlankComponent }],
          },
          { path: 'direct', component: BlankComponent, canActivate: [authGuard] },
        ]),
        { provide: AuthService, useValue: auth },
      ],
    });
    router = TestBed.inject(Router);
  });

  async function go(url: string): Promise<string> {
    await router.navigateByUrl(url);
    return router.url;
  }

  it('UR-WEB-4: a flagged, signed-in user is sent to /account with returnUrl, before the signed-in shortcut', fakeAsync(() => {
    auth.user = user({ must_change_password: true });
    auth.isAuthenticated$.next(true);
    void go('/direct?x=1');
    flush();
    expect(router.url).toBe('/account?returnUrl=%2Fdirect%3Fx%3D1');
    expect(auth.getCurrentUser).not.toHaveBeenCalled();
  }));

  it('UR-WEB-4: the same check runs as canActivateChild', fakeAsync(() => {
    auth.user = user({ must_change_password: true });
    void go('/projects');
    flush();
    expect(router.url).toBe('/account?returnUrl=%2Fprojects');
  }));

  it('UR-WEB-4: a flagged user already going to /account is let through (no loop)', fakeAsync(() => {
    auth.user = user({ must_change_password: true });
    void go('/account?returnUrl=%2Fdirect');
    flush();
    expect(router.url).toBe('/account?returnUrl=%2Fdirect');
  }));

  it('UR-WEB-4: an unflagged signed-in user goes where asked', fakeAsync(() => {
    auth.user = user();
    void go('/direct');
    flush();
    expect(router.url).toBe('/direct');
  }));

  it('UR-WEB-4: a user loaded by the check, flagged, is redirected too', fakeAsync(() => {
    auth.getCurrentUser.and.returnValue(of(user({ must_change_password: true })));
    void go('/direct');
    flush();
    expect(router.url).toBe('/account?returnUrl=%2Fdirect');
  }));

  it('UR-WEB-4: not signed in goes to /login with returnUrl, not /account', fakeAsync(() => {
    auth.getCurrentUser.and.returnValue(throwError(() => new Error('401')));
    void go('/direct');
    flush();
    expect(router.url).toBe('/login?returnUrl=%2Fdirect');
  }));
});

describe('account redirect helpers (UR-WEB-4)', () => {
  let router: Router;
  beforeEach(() => {
    TestBed.configureTestingModule({ providers: [provideRouter([])] });
    router = TestBed.inject(Router);
  });

  const unsafe = ['https://evil.example/x', '//evil.example', '/\\evil', 'javascript:alert(1)', '/a\u0000b', '', null, 42];
  for (const raw of unsafe) {
    it(`UR-WEB-4: ${JSON.stringify(raw)} is never a returnUrl (goes to the default page)`, () => {
      expect(router.serializeUrl(accountReturnTree(router, raw))).toBe('/');
    });
  }

  it('UR-WEB-4: an in-app path with query and fragment is kept as returnUrl', () => {
    expect(router.serializeUrl(accountReturnTree(router, '/projects/3?tab=jobs#a'))).toBe('/projects/3?tab=jobs#a');
  });

  it('UR-WEB-4: /account and /login are not returned to', () => {
    expect(router.serializeUrl(accountReturnTree(router, '/account'))).toBe('/');
    expect(router.serializeUrl(accountReturnTree(router, '/login'))).toBe('/');
  });

  it('UR-WEB-4: accountUrlTree is null when already on /account, drops an unsafe source', () => {
    expect(accountUrlTree(router, '/account?returnUrl=%2Fx')).toBeNull();
    expect(router.serializeUrl(accountUrlTree(router, '//evil.example')!)).toBe('/account');
    expect(router.serializeUrl(accountUrlTree(router, '/')!)).toBe('/account');
  });
});
