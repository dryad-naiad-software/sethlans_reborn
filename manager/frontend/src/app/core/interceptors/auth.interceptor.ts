// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { HttpInterceptorFn, HttpErrorResponse } from '@angular/common/http';
import { inject } from '@angular/core';
import { Router } from '@angular/router';
import { MatDialog } from '@angular/material/dialog';
import { MatSnackBar } from '@angular/material/snack-bar';
import { catchError, throwError } from 'rxjs';
import { AuthService } from '../services/auth.service';
import { accountUrlTree } from '../services/account-redirect.util';
import { currentAppUrl, loginUrlTree } from '../services/login-redirect.util';

function getCookie(name: string): string | null {
  const match = document.cookie.match(
    new RegExp('(?:^|;\\s*)' + name + '=([^;]*)')
  );
  return match ? decodeURIComponent(match[1]) : null;
}

const MUTATING_METHODS = ['POST', 'PUT', 'PATCH', 'DELETE'];

/** The code of the refusal that sends the user to the Account page. */
const PASSWORD_CHANGE_CODE = 'password_change_required';

/** Sign-in refusals (wrong password, `waiting_for_approval`) show their text on the login page. */
function isSignInRequest(url: string): boolean {
  return url.includes('/auth/login');
}

function refusalDetail(error: HttpErrorResponse): string | null {
  const detail = error.error?.detail;
  return typeof detail === 'string' && detail ? detail : null;
}

/**
 * Attaches the CSRF token (for mutating methods) and `withCredentials` to
 * every outbound request, then translates auth-related error responses into
 * UX side effects:
 *   - 401 (not the login request): close open dialogs, redirect to /login
 *     with the current page as `?returnUrl=` (#450).
 *   - 403 `password_change_required`: close open dialogs and open
 *     `/account?returnUrl=...`; no snackbar (UR-WEB-7).
 *   - any other 403 outside `auth/`: a snackbar shows the refusal's `detail`
 *     (else "Permission denied"), and `auth/user/` is reloaded so the menu
 *     follows a changed role (UR-WEB-1). Simultaneous 403s share one reload
 *     (`AuthService.reloadUser`), and the reload's own 403 is under `auth/`,
 *     so it cannot loop.
 *   - a 403 from `auth/` (sign-in refusals, the password form): no snackbar,
 *     no reload; the page shows the refusal's `detail` itself.
 */
export const authInterceptor: HttpInterceptorFn = (req, next) => {
  const authService = inject(AuthService);
  const router = inject(Router);
  const snackBar = inject(MatSnackBar);
  const dialog = inject(MatDialog);

  let modifiedReq = req.clone({ withCredentials: true });

  if (MUTATING_METHODS.includes(req.method)) {
    const csrfToken = getCookie('csrftoken');
    if (csrfToken) {
      modifiedReq = modifiedReq.clone({
        setHeaders: { 'X-CSRFToken': csrfToken },
      });
    }
  }

  const isLoginRequest = isSignInRequest(req.url);
  const isAuthRequest = req.url.includes('/auth/');

  return next(modifiedReq).pipe(
    catchError((error: HttpErrorResponse) => {
      if (error.status === 401 && !isLoginRequest) {
        authService.setUnauthenticated();
        dialog.closeAll();
        router.navigateByUrl(loginUrlTree(router, currentAppUrl(router)));
      }
      if (error.status === 403 && !isLoginRequest) {
        if (error.error?.code === PASSWORD_CHANGE_CODE) {
          const account = accountUrlTree(router, currentAppUrl(router));
          if (account) {
            dialog.closeAll();
            router.navigateByUrl(account);
          }
        } else if (!isAuthRequest) {
          snackBar.open(refusalDetail(error) ?? 'Permission denied', 'Dismiss', { duration: 5000 });
        }
        if (!isAuthRequest) {
          authService.reloadUser();
        }
      }
      return throwError(() => error);
    })
  );
};
