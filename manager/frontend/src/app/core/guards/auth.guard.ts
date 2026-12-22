// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { inject } from '@angular/core';
import { CanActivateChildFn, CanActivateFn, Router, RouterStateSnapshot } from '@angular/router';
import { map, catchError, of } from 'rxjs';
import { AuthService, UserInfo } from '../services/auth.service';
import { accountUrlTree } from '../services/account-redirect.util';
import { loginUrlTree } from '../services/login-redirect.util';

/**
 * Auth guard that checks session validity before allowing route access.
 * If no user is loaded, it verifies the session via getCurrentUser(); on
 * failure (401), it redirects to /login, remembering the requested page as
 * `?returnUrl=` so the login can return there (#450).
 *
 * A user whose password must change is sent to `/account?returnUrl=...`
 * (UR-WEB-4). That check comes before the signed-in shortcut and lets the
 * Account page itself through.
 */
export const authGuard: CanActivateFn = (_route, state) => {
  const authService = inject(AuthService);
  const router = inject(Router);

  const user = authService.user;
  if (user) {
    return verdict(router, state, user);
  }

  return authService.getCurrentUser().pipe(
    map(loaded => verdict(router, state, loaded)),
    catchError(() => of(loginUrlTree(router, state.url))),
  );
};

/** The same check for child routes (UR-WEB-4: guard runs as canActivate and canActivateChild). */
export const authChildGuard: CanActivateChildFn = (route, state) =>
  authGuard(route, state);

function verdict(router: Router, state: RouterStateSnapshot, user: UserInfo) {
  return user.must_change_password ? (accountUrlTree(router, state.url) ?? true) : true;
}
