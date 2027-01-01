// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { routes } from './app.routes';
import { adminGuard } from './core/guards/admin.guard';
import { authChildGuard, authGuard } from './core/guards/auth.guard';

describe('App routes and roles (UR-WEB-1, UR-WEB-4)', () => {
  const layout = routes.find(route => route.path === '' && route.children)!;
  const child = (path: string) => layout.children!.find(route => route.path === path)!;

  for (const path of ['workers', 'workers/:uuid', 'settings', 'users', 'logs']) {
    it(`UR-WEB-1: ${path} is behind adminGuard`, () => {
      expect(child(path).canActivate).toEqual([adminGuard]);
    });
  }

  for (const path of ['', 'projects', 'plugins', 'account', 'connect-blender']) {
    it(`UR-WEB-1: ${path || 'the dashboard'} is open to any signed-in person`, () => {
      expect(child(path).canActivate).toBeUndefined();
    });
  }

  it('UR-WEB-3: the sign-up page is a top-level route outside the signed-in layout and its guards', () => {
    const signup = routes.find(route => route.path === 'signup')!;
    expect(signup.loadComponent).toBeDefined();
    expect(signup.canActivate).toBeUndefined();
    expect(layout.children!.some(route => route.path === 'signup')).toBe(false);
  });

  it('UR-WEB-4: the layout runs the auth guard as canActivate and canActivateChild', () => {
    expect(layout.canActivate).toEqual([authGuard]);
    expect(layout.canActivateChild).toEqual([authChildGuard]);
  });
});
