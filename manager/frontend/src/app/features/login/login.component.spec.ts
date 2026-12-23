// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { TestBed } from '@angular/core/testing';
import {
  ActivatedRoute,
  Router,
  UrlTree,
  convertToParamMap,
  provideRouter,
} from '@angular/router';
import { of, throwError } from 'rxjs';
import { HttpErrorResponse } from '@angular/common/http';
import { LoginComponent } from './login.component';
import { AuthService } from '../../core/services/auth.service';

describe('LoginComponent: where a successful login goes (#450)', () => {
  let router: Router;
  let navigateSpy: jasmine.Spy;

  /** Signs in on a login page opened with `query` and returns where it went. */
  function loginWith(query: Record<string, string>): string {
    TestBed.configureTestingModule({
      imports: [LoginComponent],
      providers: [
        provideRouter([]),
        {
          provide: ActivatedRoute,
          useValue: { snapshot: { queryParamMap: convertToParamMap(query) } },
        },
        {
          provide: AuthService,
          useValue: { login: () => of({ username: 'admin', is_admin: true }) },
        },
      ],
    });
    router = TestBed.inject(Router);
    navigateSpy = spyOn(router, 'navigateByUrl').and.resolveTo(true);
    const component = TestBed.createComponent(LoginComponent).componentInstance;
    component.form.setValue({ username: 'admin', password: 'secret' });
    component.onLogin();
    expect(navigateSpy).toHaveBeenCalledTimes(1);
    return router.serializeUrl(navigateSpy.calls.mostRecent().args[0] as UrlTree);
  }

  it('#450: goes to the accepted returnUrl, keeping its query and fragment', () => {
    expect(loginWith({ returnUrl: '/connect-blender?code=1#top' }))
      .toBe('/connect-blender?code=1#top');
  });

  it('#450: goes to the default page when there is no returnUrl', () => {
    expect(loginWith({})).toBe('/');
  });

  // #450: anything that is not a same-origin, in-app path, and the login
  // page itself (no loop), falls back to the default page.
  const rejected = [
    '//evil.example',
    'https://evil.example',
    '/\\evil',
    '/login',
    '/login?returnUrl=%2Fprojects',
    '/%6Cogin',
    '',
    'projects',
    '/projects\n',
    '/\t/evil.example',
  ];
  for (const returnUrl of rejected) {
    it(`#450: refuses returnUrl ${JSON.stringify(returnUrl)} and goes to the default page`, () => {
      expect(loginWith({ returnUrl })).toBe('/');
    });
  }
});

describe('LoginComponent: a refused sign-in (UR-WEB-3, UR-WEB-7)', () => {
  it('UR-WEB-7: shows the detail of waiting_for_approval as a plain message', () => {
    TestBed.configureTestingModule({
      imports: [LoginComponent],
      providers: [
        provideRouter([]),
        { provide: ActivatedRoute, useValue: { snapshot: { queryParamMap: convertToParamMap({}) } } },
        {
          provide: AuthService,
          useValue: {
            signUpState: () => of({ enabled: false, needs_approval: true }),
            login: () => throwError(() => new HttpErrorResponse({
              status: 403,
              error: { code: 'waiting_for_approval', detail: 'Your account is waiting for an administrator to approve it.' },
            })),
          },
        },
      ],
    });
    const fixture = TestBed.createComponent(LoginComponent);
    fixture.componentInstance.form.setValue({ username: 'new', password: 'secret' });
    fixture.componentInstance.onLogin();
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('.error-message').textContent)
      .toContain('waiting for an administrator to approve it');
  });
});
