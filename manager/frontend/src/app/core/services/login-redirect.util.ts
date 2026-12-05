// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { PRIMARY_OUTLET, Router, UrlTree } from '@angular/router';

/**
 * Sending a signed-out user to the login page and back again (#450).
 *
 * Everything that sends the user to `/login` because the session is gone
 * (route guards, the HTTP interceptor) builds the login URL here, so the
 * page they asked for travels along as `?returnUrl=...`. The login page
 * reads it back with `returnUrlTree()` and goes there after signing in.
 */

/** The query parameter on `/login` that holds the page to return to. */
export const RETURN_URL_PARAM = 'returnUrl';

/** Where a login goes when there is no acceptable return URL. */
export const DEFAULT_PAGE = '/';

const LOGIN_SEGMENT = 'login';
const CONTROL_CHARS = /[\u0000-\u001f\u007f]/;

/**
 * The in-app page `raw` names, or `null` when it is not acceptable.
 *
 * Accepted: a string starting with a single `/` (not `//`), with no
 * backslash and no control character, that is not the login page itself.
 * Anything else (another origin, a scheme, an empty value, a non-string)
 * is refused. Query string and fragment are kept.
 */
export function safeReturnUrl(router: Router, raw: unknown): UrlTree | null {
  if (!isInAppPath(raw)) {
    return null;
  }
  const tree = router.parseUrl(raw);
  return isLoginPage(tree) ? null : tree;
}

/** The page to open after a login: the accepted return URL, else the default page. */
export function returnUrlTree(router: Router, raw: unknown): UrlTree {
  return safeReturnUrl(router, raw) ?? router.parseUrl(DEFAULT_PAGE);
}

/**
 * The login page, remembering `fromUrl` (the page the user asked for).
 *
 * When `fromUrl` is the login page itself (for example several requests
 * fail at once), its own return URL is kept rather than lost. The default
 * page needs no return URL.
 */
export function loginUrlTree(router: Router, fromUrl: string): UrlTree {
  const target = returnTarget(router, fromUrl);
  const returnUrl = target ? router.serializeUrl(target) : DEFAULT_PAGE;
  return router.createUrlTree(
    ['/', LOGIN_SEGMENT],
    returnUrl === DEFAULT_PAGE ? {} : { queryParams: { [RETURN_URL_PARAM]: returnUrl } },
  );
}

/**
 * The URL the user is on or, while a navigation runs, the one being opened.
 *
 * A request that fails inside a route guard runs before the router has
 * committed the new URL, so `router.url` still shows the previous page.
 */
export function currentAppUrl(router: Router): string {
  const navigation = router.currentNavigation();
  const target = navigation?.finalUrl ?? navigation?.extractedUrl;
  return target ? router.serializeUrl(target) : router.url;
}

function returnTarget(router: Router, fromUrl: string): UrlTree | null {
  if (!isInAppPath(fromUrl)) {
    return null;
  }
  const from = router.parseUrl(fromUrl);
  return isLoginPage(from)
    ? safeReturnUrl(router, from.queryParams[RETURN_URL_PARAM])
    : from;
}

/** A single leading `/`, no backslash, no control character. */
function isInAppPath(raw: unknown): raw is string {
  return typeof raw === 'string'
    && raw.startsWith('/')
    && !raw.startsWith('//')
    && !raw.includes('\\')
    && !CONTROL_CHARS.test(raw);
}

function isLoginPage(tree: UrlTree): boolean {
  return tree.root.children[PRIMARY_OUTLET]?.segments[0]?.path === LOGIN_SEGMENT;
}
