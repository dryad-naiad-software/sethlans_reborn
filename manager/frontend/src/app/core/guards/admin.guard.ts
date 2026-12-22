// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { inject } from '@angular/core';
import { CanActivateFn, Router } from '@angular/router';
import { catchError, map, of } from 'rxjs';
import { AuthService } from '../services/auth.service';
import { loginUrlTree } from '../services/login-redirect.util';

/**
 * Admin guard — allows route access only to authenticated users with `is_admin === true`.
 *
 * Behavior:
 *   - If `authService.user?.is_admin` is true, allow.
 *   - If a user is loaded but not an admin, redirect to `/`.
 *   - If no user is loaded yet, attempt `getCurrentUser()` and recheck.
 *   - On auth failure (401), redirect to `/login` with the requested page as
 *     `?returnUrl=` (mirroring `authGuard`, #450).
 */
export const adminGuard: CanActivateFn = (_route, state) => {
  const authService = inject(AuthService);
  const router = inject(Router);

  const currentUser = authService.user;
  if (currentUser) {
    if (currentUser.is_admin) {
      return true;
    }
    router.navigate(['/']);
    return false;
  }

  return authService.getCurrentUser().pipe(
    map(user => {
      if (user.is_admin) {
        return true;
      }
      router.navigate(['/']);
      return false;
    }),
    catchError(() => of(loginUrlTree(router, state.url))),
  );
};
