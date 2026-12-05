// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { inject } from '@angular/core';
import { CanActivateFn, Router } from '@angular/router';
import { map, catchError, of } from 'rxjs';
import { AuthService } from '../services/auth.service';
import { loginUrlTree } from '../services/login-redirect.util';

/**
 * Auth guard that checks session validity before allowing route access.
 * If not authenticated, attempts to verify session via getCurrentUser().
 * On failure (401), redirects to /login, remembering the requested page
 * as `?returnUrl=` so the login can return there (#450).
 */
export const authGuard: CanActivateFn = (_route, state) => {
  const authService = inject(AuthService);
  const router = inject(Router);

  if (authService.isAuthenticated$.value) {
    return true;
  }

  return authService.getCurrentUser().pipe(
    map(() => true),
    catchError(() => of(loginUrlTree(router, state.url))),
  );
};
