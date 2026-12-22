// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { PRIMARY_OUTLET, Router, UrlTree } from '@angular/router';
import { DEFAULT_PAGE, RETURN_URL_PARAM, safeReturnUrl } from './login-redirect.util';

/**
 * Sending a user whose password must change to the Account page and back.
 *
 * The route guard and the HTTP interceptor build the `/account` URL here;
 * the page reads `?returnUrl=` with `accountReturnTree()`.
 */
export const ACCOUNT_SEGMENT = 'account';

/** True when `tree` is the Account page. */
export function isAccountPage(tree: UrlTree): boolean {
  return tree.root.children[PRIMARY_OUTLET]?.segments[0]?.path === ACCOUNT_SEGMENT;
}

/**
 * The Account page remembering `fromUrl`, or `null` when `fromUrl` already is
 * the Account page (nothing to redirect). A `fromUrl` that is not an in-app
 * path, or is the login page, is not remembered.
 */
export function accountUrlTree(router: Router, fromUrl: string): UrlTree | null {
  const from = safeReturnUrl(router, fromUrl);
  if (from && isAccountPage(from)) {
    return null;
  }
  const returnUrl = from ? router.serializeUrl(from) : DEFAULT_PAGE;
  return router.createUrlTree(
    ['/', ACCOUNT_SEGMENT],
    returnUrl === DEFAULT_PAGE ? {} : { queryParams: { [RETURN_URL_PARAM]: returnUrl } },
  );
}

/** Where the Account page goes after the change: an in-app, non-account `raw`, else the default page. */
export function accountReturnTree(router: Router, raw: unknown): UrlTree {
  const tree = safeReturnUrl(router, raw);
  return tree && !isAccountPage(tree) ? tree : router.parseUrl(DEFAULT_PAGE);
}
