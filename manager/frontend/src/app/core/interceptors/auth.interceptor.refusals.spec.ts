// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { TestBed } from '@angular/core/testing';
import { HttpClient, provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Router, UrlTree, provideRouter } from '@angular/router';
import { MatDialog } from '@angular/material/dialog';
import { MatSnackBar } from '@angular/material/snack-bar';
import { authInterceptor } from './auth.interceptor';

const STATUS = (status: number) => ({ status, statusText: 'x' });

describe('authInterceptor: refusals (UR-WEB-1, UR-WEB-7)', () => {
  let http: HttpClient;
  let httpMock: HttpTestingController;
  let router: Router;
  let dialog: jasmine.SpyObj<MatDialog>;
  let snack: jasmine.SpyObj<MatSnackBar>;
  let navigate: jasmine.Spy;
  let order: string[];

  function configure(currentUrl: string): void {
    order = [];
    dialog = jasmine.createSpyObj('MatDialog', ['closeAll']);
    dialog.closeAll.and.callFake(() => { order.push('closeAll'); });
    snack = jasmine.createSpyObj('MatSnackBar', ['open']);
    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(withInterceptors([authInterceptor])),
        provideHttpClientTesting(),
        provideRouter([]),
        { provide: MatDialog, useValue: dialog },
        { provide: MatSnackBar, useValue: snack },
      ],
    });
    router = TestBed.inject(Router);
    spyOnProperty(router, 'url', 'get').and.returnValue(currentUrl);
    navigate = spyOn(router, 'navigateByUrl').and.callFake(() => { order.push('navigate'); return Promise.resolve(true); });
    http = TestBed.inject(HttpClient);
    httpMock = TestBed.inject(HttpTestingController);
  }

  afterEach(() => httpMock.verify());

  const target = (): string => router.serializeUrl(navigate.calls.mostRecent().args[0] as UrlTree);

  it('UR-WEB-7: a 401 closes open dialogs before it navigates to /login', () => {
    configure('/projects');
    http.get('/api/projects/').subscribe({ error: () => undefined });
    httpMock.expectOne('/api/projects/').flush({}, STATUS(401));
    expect(order).toEqual(['closeAll', 'navigate']);
    expect(target()).toBe('/login?returnUrl=%2Fprojects');
  });

  it('UR-WEB-7: password_change_required closes dialogs, opens /account?returnUrl, shows no snackbar', () => {
    configure('/projects/7');
    http.get('/api/projects/').subscribe({ error: () => undefined });
    httpMock.expectOne('/api/projects/').flush(
      { code: 'password_change_required', detail: 'Change your password.' }, STATUS(403));
    expect(order).toEqual(['closeAll', 'navigate']);
    expect(target()).toBe('/account?returnUrl=%2Fprojects%2F7');
    expect(snack.open).not.toHaveBeenCalled();
    httpMock.expectOne('/api/auth/user/').flush({});
  });

  it('UR-WEB-7: password_change_required while already on /account does not navigate or close dialogs', () => {
    configure('/account?returnUrl=%2F');
    http.get('/api/projects/').subscribe({ error: () => undefined });
    httpMock.expectOne('/api/projects/').flush({ code: 'password_change_required', detail: 'x' }, STATUS(403));
    expect(navigate).not.toHaveBeenCalled();
    expect(dialog.closeAll).not.toHaveBeenCalled();
    httpMock.expectOne('/api/auth/user/').flush({});
  });

  for (const [label, body] of [
    ['waiting_for_approval', { code: 'waiting_for_approval', detail: 'Wait.' }],
    ['a wrong-password 403', { detail: 'Wrong username or password.' }],
  ] as const) {
    it(`UR-WEB-7: a sign-in refusal (${label}) shows no snackbar, no redirect, no user reload`, () => {
      configure('/login');
      http.post('/api/auth/login/', {}).subscribe({ error: () => undefined });
      httpMock.expectOne('/api/auth/login/').flush(body, STATUS(403));
      expect(snack.open).not.toHaveBeenCalled();
      expect(navigate).not.toHaveBeenCalled();
      expect(dialog.closeAll).not.toHaveBeenCalled();
    });
  }

  it('UR-WEB-1: another 403 reloads auth/user/ once and shows the refusal detail', () => {
    configure('/workers');
    let seen = 0;
    http.get('/api/workers/').subscribe({ error: e => { seen = e.status; } });
    httpMock.expectOne('/api/workers/').flush({ detail: 'Admins only.' }, STATUS(403));
    expect(seen).toBe(403);
    expect(snack.open.calls.mostRecent().args[0]).toBe('Admins only.');
    expect(navigate).not.toHaveBeenCalled();
    httpMock.expectOne('/api/auth/user/').flush({
      username: 'ana', is_admin: false, may_send_unreal: false, must_change_password: false,
    });
  });

  it('UR-WEB-1: a 403 without a detail says "Permission denied"', () => {
    configure('/workers');
    http.get('/api/workers/').subscribe({ error: () => undefined });
    httpMock.expectOne('/api/workers/').flush('nope', STATUS(403));
    expect(snack.open.calls.mostRecent().args[0]).toBe('Permission denied');
    httpMock.expectOne('/api/auth/user/').flush({});
  });

  it('UR-WEB-1: the reload of auth/user/ answering 403 does not reload again (no loop)', () => {
    configure('/workers');
    http.get('/api/workers/').subscribe({ error: () => undefined });
    httpMock.expectOne('/api/workers/').flush({ detail: 'x' }, STATUS(403));
    httpMock.expectOne('/api/auth/user/').flush({ detail: 'x' }, STATUS(403));
    expect(httpMock.match('/api/auth/user/').length).toBe(0);
  });

  it('UR-WEB-1: several 403s on one page share one auth/user/ reload', () => {
    configure('/projects');
    for (const url of ['/api/a/', '/api/b/', '/api/c/']) {
      http.get(url).subscribe({ error: () => undefined });
    }
    for (const url of ['/api/a/', '/api/b/', '/api/c/']) {
      httpMock.expectOne(url).flush({ detail: 'x' }, STATUS(403));
    }
    httpMock.expectOne('/api/auth/user/').flush({});
    expect(httpMock.match('/api/auth/user/').length).toBe(0);
    http.get('/api/d/').subscribe({ error: () => undefined });
    httpMock.expectOne('/api/d/').flush({ detail: 'x' }, STATUS(403));
    httpMock.expectOne('/api/auth/user/').flush({});
  });

  it('UR-WEB-1: a 403 from an auth/ URL shows no snackbar and does not reload the user', () => {
    configure('/account');
    http.post('/api/auth/password/', {}).subscribe({ error: () => undefined });
    httpMock.expectOne('/api/auth/password/').flush({ detail: 'CSRF.' }, STATUS(403));
    expect(snack.open).not.toHaveBeenCalled();
    expect(httpMock.match('/api/auth/user/').length).toBe(0);
  });
});
