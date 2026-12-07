// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component } from '@angular/core';
import { TestBed, fakeAsync, flush } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';
import { provideHttpClient, withInterceptors } from '@angular/common/http';
import {
  HttpTestingController,
  provideHttpClientTesting,
} from '@angular/common/http/testing';
import { MatSnackBar } from '@angular/material/snack-bar';
import { authGuard } from './auth.guard';
import { authInterceptor } from '../interceptors/auth.interceptor';

@Component({ template: '' })
class BlankComponent {}

describe('authGuard', () => {
  describe('#450: a deep link opened with an expired session (guard + interceptor)', () => {
    let router: Router;
    let httpMock: HttpTestingController;

    beforeEach(() => {
      TestBed.configureTestingModule({
        providers: [
          provideRouter([
            { path: 'login', component: BlankComponent },
            { path: 'connect-blender', component: BlankComponent, canActivate: [authGuard] },
          ]),
          provideHttpClient(withInterceptors([authInterceptor])),
          provideHttpClientTesting(),
          { provide: MatSnackBar, useValue: jasmine.createSpyObj('MatSnackBar', ['open']) },
        ],
      });
      router = TestBed.inject(Router);
      httpMock = TestBed.inject(HttpTestingController);
    });

    afterEach(() => httpMock.verify());

    // DRF answers a browser with no session 401 (#454, once 403); a client token gets 401.
    for (const status of [401, 403]) {
      it(`#450: lands on /login?returnUrl=/connect-blender when the user check is ${status}`, fakeAsync(() => {
        void router.navigateByUrl('/connect-blender');
        flush();
        httpMock.expectOne('/api/auth/user/').flush(
          { detail: 'Authentication credentials were not provided.' },
          { status, statusText: 'Denied' },
        );
        flush();

        const tree = router.parseUrl(router.url);
        expect(router.url.split('?')[0]).toBe('/login');
        expect(tree.queryParams['returnUrl']).toBe('/connect-blender');
      }));
    }
  });
});
