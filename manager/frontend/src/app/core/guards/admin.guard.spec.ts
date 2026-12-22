// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { TestBed } from '@angular/core/testing';
import {
  ActivatedRouteSnapshot,
  Router,
  RouterStateSnapshot,
  UrlTree,
  provideRouter,
} from '@angular/router';
import { BehaviorSubject, of, throwError } from 'rxjs';
import { adminGuard } from './admin.guard';
import { AuthService, UserInfo } from '../services/auth.service';

describe('adminGuard', () => {
  let router: Router;
  let navigateSpy: jasmine.Spy;
  let authStub: AuthServiceStub;

  /**
   * Stub for AuthService that exposes the same surface (`user` getter,
   * `getCurrentUser()`, `isAuthenticated$`) the real service does.
   * The `user` getter is backed by a settable `_user` field so each test
   * can seed admin / non-admin / null state without poking internals.
   */
  class AuthServiceStub {
    _user: UserInfo | null = null;
    isAuthenticated$ = new BehaviorSubject<boolean>(false);
    getCurrentUser = jasmine.createSpy('getCurrentUser');
    get user(): UserInfo | null {
      return this._user;
    }
  }

  beforeEach(() => {
    authStub = new AuthServiceStub();

    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        { provide: AuthService, useValue: authStub },
      ],
    });
    router = TestBed.inject(Router);
    navigateSpy = spyOn(router, 'navigate').and.resolveTo(true);
  });

  const state = { url: '/admin/system-status' } as RouterStateSnapshot;

  function runGuard(): boolean | Promise<boolean | UrlTree> {
    return TestBed.runInInjectionContext(() =>
      adminGuard({} as ActivatedRouteSnapshot, state),
    ) as boolean | Promise<boolean | UrlTree>;
  }

  /** Helper: subscribe to the guard observable and resolve the first value. */
  async function runGuardAsync(): Promise<boolean | UrlTree> {
    const result = runGuard();
    if (typeof result === 'boolean') return result;
    // CanActivateFn may also return Observable<boolean> | Promise<boolean>;
    // pipe through a Promise to await any async path.
    return await new Promise<boolean | UrlTree>((resolve, reject) => {
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      const r: any = result;
      if (r && typeof r.subscribe === 'function') {
        r.subscribe({ next: (v: boolean | UrlTree) => resolve(v), error: reject });
      } else if (r && typeof r.then === 'function') {
        r.then(resolve, reject);
      } else {
        resolve(r as boolean);
      }
    });
  }

  describe('user already loaded', () => {
    it('should allow navigation when user is an admin', () => {
      authStub._user = { username: 'admin', is_admin: true, may_send_unreal: true, must_change_password: false };
      const result = runGuard();
      expect(result).toBeTrue();
      expect(navigateSpy).not.toHaveBeenCalled();
      expect(authStub.getCurrentUser).not.toHaveBeenCalled();
    });

    it('should redirect to / and return false for non-admin user', () => {
      authStub._user = { username: 'alice', is_admin: false, may_send_unreal: false, must_change_password: false };
      const result = runGuard();
      expect(result).toBeFalse();
      expect(navigateSpy).toHaveBeenCalledOnceWith(['/']);
    });
  });

  describe('user not yet loaded — fetch via getCurrentUser()', () => {
    it('should allow navigation when fetch resolves to an admin user', async () => {
      authStub.getCurrentUser.and.returnValue(
        of({ username: 'admin', is_admin: true } as UserInfo),
      );
      const result = await runGuardAsync();
      expect(result).toBeTrue();
      expect(authStub.getCurrentUser).toHaveBeenCalledTimes(1);
      expect(navigateSpy).not.toHaveBeenCalled();
    });

    it('should redirect to / when fetch resolves to non-admin user', async () => {
      authStub.getCurrentUser.and.returnValue(
        of({ username: 'bob', is_admin: false } as UserInfo),
      );
      const result = await runGuardAsync();
      expect(result).toBeFalse();
      expect(navigateSpy).toHaveBeenCalledOnceWith(['/']);
    });

    it('#450: should redirect to /login?returnUrl=<requested page> on getCurrentUser() failure', async () => {
      authStub.getCurrentUser.and.returnValue(
        throwError(() => new Error('401')),
      );
      const result = await runGuardAsync();
      expect(result).toBeInstanceOf(UrlTree);
      expect(router.serializeUrl(result as UrlTree))
        .toBe('/login?returnUrl=%2Fadmin%2Fsystem-status');
      expect(navigateSpy).not.toHaveBeenCalled();
    });
  });
});
