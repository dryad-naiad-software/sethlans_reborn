// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { TestBed } from '@angular/core/testing';
import { Router, UrlTree, provideRouter } from '@angular/router';
import { loginUrlTree, safeReturnUrl } from './login-redirect.util';

describe('loginUrlTree (#450)', () => {
  let router: Router;

  beforeEach(() => {
    TestBed.configureTestingModule({ providers: [provideRouter([])] });
    router = TestBed.inject(Router);
  });

  function loginFrom(fromUrl: string): { path: string; returnUrl: unknown } {
    const tree = loginUrlTree(router, fromUrl);
    return {
      path: router.serializeUrl(tree).split('?')[0],
      returnUrl: tree.queryParams['returnUrl'],
    };
  }

  it('#450: carries the page the user was on, with query and fragment', () => {
    expect(loginFrom('/projects/7?tab=jobs#frames'))
      .toEqual({ path: '/login', returnUrl: '/projects/7?tab=jobs#frames' });
  });

  it('#450: adds no returnUrl for the default page', () => {
    expect(loginFrom('/')).toEqual({ path: '/login', returnUrl: undefined });
  });

  it('#450: keeps the return URL when already on the login page (several 401s at once)', () => {
    expect(loginFrom('/login?returnUrl=%2Fconnect-blender'))
      .toEqual({ path: '/login', returnUrl: '/connect-blender' });
  });

  it('#450: drops an unsafe return URL already on the login page', () => {
    expect(loginFrom('/login?returnUrl=%2F%2Fevil.example'))
      .toEqual({ path: '/login', returnUrl: undefined });
  });

  it('#450: accepts an encoded-slash path but keeps it in-app (one "/" then %2F)', () => {
    const tree = safeReturnUrl(router, '/%2F%2Fevil.example');
    expect(tree).not.toBeNull();
    expect(router.serializeUrl(tree as UrlTree)).toBe('/%2F%2Fevil.example');
  });
});
