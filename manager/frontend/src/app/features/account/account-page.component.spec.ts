// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ActivatedRoute, Router, UrlTree, convertToParamMap, provideRouter } from '@angular/router';
import { MatDialog } from '@angular/material/dialog';
import { MatSnackBar } from '@angular/material/snack-bar';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { of } from 'rxjs';
import { AuthService, UserInfo } from '../../core/services/auth.service';
import { TOKENS_URL, clientTokenFixture } from '../plugins/client-token.fixtures';
import { AccountPageComponent } from './account-page.component';

const USER_URL = '/api/auth/user/';
const PASSWORD_URL = '/api/auth/password/';
const PHONE_CODE_URL = '/api/auth/second-step/';

function user(over: Partial<UserInfo> = {}): UserInfo {
  return { username: 'ana', is_admin: false, may_send_unreal: false, must_change_password: false, ...over };
}

describe('AccountPageComponent (UR-WEB-4)', () => {
  let fixture: ComponentFixture<AccountPageComponent>;
  let http: HttpTestingController;
  let router: Router;
  let navigate: jasmine.Spy;
  let dialog: jasmine.SpyObj<MatDialog>;
  let snack: jasmine.SpyObj<MatSnackBar>;
  let auth: AuthService;

  function render(current: UserInfo, query: Record<string, string> = {}): HTMLElement {
    dialog = jasmine.createSpyObj('MatDialog', ['open']);
    snack = jasmine.createSpyObj('MatSnackBar', ['open']);
    TestBed.configureTestingModule({
      imports: [AccountPageComponent, NoopAnimationsModule],
      providers: [
        provideHttpClient(), provideHttpClientTesting(), provideRouter([]),
        { provide: MatDialog, useValue: dialog },
        { provide: MatSnackBar, useValue: snack },
        { provide: ActivatedRoute, useValue: { snapshot: { queryParamMap: convertToParamMap(query) } } },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    router = TestBed.inject(Router);
    navigate = spyOn(router, 'navigateByUrl').and.resolveTo(true);
    auth = TestBed.inject(AuthService);
    auth.getCurrentUser().subscribe();
    http.expectOne(USER_URL).flush(current);
    fixture = TestBed.createComponent(AccountPageComponent);
    fixture.detectChanges();
    answerPhoneCode();
    return fixture.nativeElement;
  }

  /** The phone code section (its own spec) reads its state; it is off here. Returns how often it asked. */
  function answerPhoneCode(): number {
    const asked = http.match(PHONE_CODE_URL);
    asked.forEach(req => req.flush({ on: false, turned_on_at: null, backup_codes_left: 0, computers: [] }));
    fixture.detectChanges();
    return asked.length;
  }

  afterEach(() => http.verify());

  function type(el: HTMLElement, name: string, value: string): void {
    const input = el.querySelector(`input[formcontrolname="${name}"]`) as HTMLInputElement;
    input.value = value;
    input.dispatchEvent(new Event('input'));
  }

  function fill(el: HTMLElement, current = 'old-secret', next = 'new-secret-1', confirm = next): void {
    type(el, 'current_password', current);
    type(el, 'new_password', next);
    type(el, 'confirm', confirm);
    fixture.detectChanges();
  }

  function submit(el: HTMLElement): void {
    (el.querySelector('.change-btn') as HTMLButtonElement).click();
    fixture.detectChanges();
  }

  it('UR-WEB-4: while the flag is set only the password form and Sign out are shown', () => {
    const el = render(user({ must_change_password: true }));
    expect(el.querySelector('app-password-form')).not.toBeNull();
    expect(el.querySelector('.signout-btn')).not.toBeNull();
    expect(el.querySelector('app-connected-computers')).toBeNull();
    expect(el.querySelector('app-phone-code')).toBeNull();
    http.expectNone(TOKENS_URL);
  });

  it('UR-WEB-4: without the flag the own computers of both kinds are listed and can be revoked', () => {
    const el = render(user());
    const lists = http.match(TOKENS_URL);
    expect(lists.length).toBe(2);
    const rows = [
      clientTokenFixture({ id: 5, name: 'blender-pc' }),
      clientTokenFixture({ id: 6, name: 'unreal-pc', client_kind: 'unreal' }),
    ];
    lists.forEach(req => req.flush(rows));
    fixture.detectChanges();
    expect(el.textContent).toContain('blender-pc');
    expect(el.textContent).toContain('unreal-pc');
    expect(el.querySelector('.signout-btn')).toBeNull();

    dialog.open.and.returnValue({ afterClosed: () => of(true) } as never);
    (el.querySelector('.revoke') as HTMLButtonElement).click();
    const del = http.expectOne(`${TOKENS_URL}5/`);
    expect(del.request.method).toBe('DELETE');
    del.flush(null, { status: 204, statusText: 'No Content' });
    fixture.detectChanges();
    expect(el.textContent).not.toContain('blender-pc');
  });

  it('UR-WEB-4: an admin sees only their own computers, not other users\' rows', () => {
    const el = render(user({ is_admin: true }));
    const rows = [
      clientTokenFixture({ id: 5, name: 'my-pc', username: 'ana' }),
      clientTokenFixture({ id: 7, name: 'bobs-pc', username: 'bob' }),
    ];
    http.match(TOKENS_URL).forEach(req => req.flush(rows));
    fixture.detectChanges();
    expect(el.textContent).toContain('my-pc');
    expect(el.textContent).not.toContain('bobs-pc');
  });

  it('UR-WEB-4: the form needs matching new passwords before it can be sent', () => {
    const el = render(user());
    http.match(TOKENS_URL);
    fill(el, 'old-secret', 'new-secret-1', 'other');
    expect((el.querySelector('.change-btn') as HTMLButtonElement).disabled).toBe(true);
    expect(el.querySelector('.mismatch-error')).not.toBeNull();
  });

  it('UR-WEB-4: after the 204 the page reloads auth/user/ and continues to returnUrl', () => {
    const el = render(user({ must_change_password: true }), { returnUrl: '/projects/3?tab=jobs' });
    fill(el);
    submit(el);
    const post = http.expectOne(PASSWORD_URL);
    expect(post.request.body).toEqual({ current_password: 'old-secret', new_password: 'new-secret-1' });
    expect(navigate).not.toHaveBeenCalled();
    post.flush(null, { status: 204, statusText: 'No Content' });
    http.expectOne(USER_URL).flush(user());
    expect(auth.user?.must_change_password).toBe(false);
    expect(router.serializeUrl(navigate.calls.mostRecent().args[0] as UrlTree)).toBe('/projects/3?tab=jobs');
  });

  for (const raw of ['https://evil.example/', '//evil.example', '/account']) {
    it(`UR-WEB-4: an unsafe returnUrl (${raw}) falls back to the default page`, () => {
      const el = render(user({ must_change_password: true }), { returnUrl: raw });
      fill(el);
      submit(el);
      http.expectOne(PASSWORD_URL).flush(null, { status: 204, statusText: 'No Content' });
      http.expectOne(USER_URL).flush(user());
      expect(router.serializeUrl(navigate.calls.mostRecent().args[0] as UrlTree)).toBe('/');
    });
  }

  it('UR-WEB-4: an unflagged change with no returnUrl stays on the page and says so', () => {
    const el = render(user());
    http.match(TOKENS_URL);
    fill(el);
    submit(el);
    http.expectOne(PASSWORD_URL).flush(null, { status: 204, statusText: 'No Content' });
    http.expectOne(USER_URL).flush(user());
    expect(navigate).not.toHaveBeenCalled();
    expect(snack.open.calls.mostRecent().args[0]).toBe('Password changed');
    expect(answerPhoneCode()).withContext('the remembered computers were forgotten').toBe(1);
  });

  it('UR-WEB-4: 400 field errors are shown and the typed input stays', () => {
    const el = render(user({ must_change_password: true }));
    fill(el);
    submit(el);
    http.expectOne(PASSWORD_URL).flush(
      { new_password: ['This password is too short.', 'This password is too common.'] },
      { status: 400, statusText: 'Bad Request' });
    fixture.detectChanges();
    const messages = Array.from(el.querySelectorAll('.new-error')).map(p => p.textContent?.trim());
    expect(messages).toEqual(['This password is too short.', 'This password is too common.']);
    expect((el.querySelector('input[formcontrolname="new_password"]') as HTMLInputElement).value).toBe('new-secret-1');
    expect(navigate).not.toHaveBeenCalled();
  });

  const refusals: [number, object, string][] = [
    [400, { code: 'wrong_password', detail: 'The current password is wrong.' }, 'The current password is wrong.'],
    [409, { code: 'password_changed', detail: 'Your password was changed meanwhile. Sign in again.' },
      'Your password was changed meanwhile. Sign in again.'],
    [429, { code: 'too_many_attempts', detail: 'Too many attempts.' }, 'Too many attempts.'],
  ];
  for (const [status, body, text] of refusals) {
    it(`UR-WEB-4: the detail of a ${status} refusal is shown`, () => {
      const el = render(user({ must_change_password: true }));
      fill(el);
      submit(el);
      http.expectOne(PASSWORD_URL).flush(body, { status, statusText: 'x' });
      fixture.detectChanges();
      expect(el.querySelector('.detail-error')?.textContent?.trim()).toBe(text);
      expect((el.querySelector('input[formcontrolname="current_password"]') as HTMLInputElement).value).toBe('old-secret');
    });
  }

  it('UR-WEB-4: Sign out logs out and opens /login', () => {
    const el = render(user({ must_change_password: true }));
    const navSpy = spyOn(router, 'navigate').and.resolveTo(true);
    (el.querySelector('.signout-btn') as HTMLButtonElement).click();
    http.expectOne('/api/auth/logout/').flush(null);
    expect(navSpy).toHaveBeenCalledWith(['/login']);
  });

  it('#871: "Start new projects in" shows the stored way and saves another one', () => {
    const el = render(user({ new_project_mode: 'advanced' }));
    http.match(r => r.url.startsWith(TOKENS_URL)).forEach(r => r.flush([]));
    const radios = el.querySelectorAll<HTMLInputElement>('.start-mode input');
    expect(radios[1].checked).toBeTrue();
    radios[0].click();
    const put = http.expectOne('/api/auth/new-project-mode/');
    expect(put.request.body).toEqual({ new_project_mode: 'guided' });
    put.flush({ new_project_mode: 'guided' });
    expect(auth.user!.new_project_mode).toBe('guided');
  });
});
