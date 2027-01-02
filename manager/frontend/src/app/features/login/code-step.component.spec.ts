// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ActivatedRoute, Router, UrlTree, convertToParamMap, provideRouter } from '@angular/router';
import { LoginComponent } from './login.component';

const CODE_URL = '/api/auth/login/second-step/';
const WRONG = { code: 'wrong_code', detail: 'That code is not right. Use the newest one from your phone.' };

describe('The code step of the sign-in page', () => {
  let http: HttpTestingController;
  let fixture: ComponentFixture<LoginComponent>;
  let page: HTMLElement;
  let goTo: jasmine.Spy;

  /** Sends the right password of an account with the phone code on, to a manager whose clock is `behind` seconds behind. */
  function askedForCode(behind = 0): void {
    TestBed.configureTestingModule({
      imports: [LoginComponent],
      providers: [
        provideHttpClient(), provideHttpClientTesting(), provideRouter([]),
        { provide: ActivatedRoute, useValue: { snapshot: { queryParamMap: convertToParamMap({ returnUrl: '/projects' }) } } },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    goTo = spyOn(TestBed.inject(Router), 'navigateByUrl').and.resolveTo(true);
    fixture = TestBed.createComponent(LoginComponent);
    page = fixture.nativeElement;
    document.body.appendChild(page);
    fixture.detectChanges();
    http.expectOne('/api/auth/signup/').flush({ enabled: true, needs_approval: true });
    fixture.componentInstance.form.setValue({ username: 'ana', password: 'secret' });
    fixture.componentInstance.onLogin();
    answer('/api/auth/login/', 403, {
      code: 'second_step_required', detail: 'Enter the code from your phone.', expires_in: 300,
      manager_time: Math.floor(Date.now() / 1000) - behind,
    });
  }

  function answer(url: string, status: number, body: object): void {
    http.expectOne(url).flush(body, { status, statusText: 'x' });
    fixture.detectChanges();
  }

  const field = () => page.querySelector<HTMLInputElement>('input[formcontrolname=code]')!;
  const text = (selector: string) => page.querySelector(selector)?.textContent?.trim();
  const click = (selector: string) => {
    page.querySelector<HTMLElement>(selector)!.click();
    fixture.detectChanges();
  };

  function send(code: string): void {
    field().value = code;
    field().dispatchEvent(new Event('input'));
    fixture.detectChanges();
    click('button[type=submit]');
  }

  /** The typed code is ready to be replaced by the next one. */
  function expectSelected(): void {
    expect(document.activeElement).toBe(field());
    expect([field().selectionStart, field().selectionEnd]).toEqual([0, field().value.length]);
  }

  afterEach(() => {
    http.verify();
    page.remove();
  });

  it('asks in the same card, the cursor in the field and the tick box empty, and then goes where the person wanted', () => {
    askedForCode();
    expect(text('mat-card-title')).toBe('Code from your phone');
    expect(document.activeElement).toBe(field());
    expect(field().getAttribute('autocomplete')).toBe('one-time-code');
    expect(page.querySelector<HTMLInputElement>('input[type=checkbox]')!.checked).toBeFalse();
    expect(goTo).not.toHaveBeenCalled();

    send('123 456');
    const request = http.expectOne(CODE_URL);
    expect(request.request.body).toEqual({ code: '123 456', remember: false });
    request.flush({ username: 'ana', is_admin: false });
    expect(TestBed.inject(Router).serializeUrl(goTo.calls.mostRecent().args[0] as UrlTree)).toBe('/projects');
  });

  it('asks the manager nothing while the field is empty', () => {
    askedForCode();
    send(' ');
    http.expectNone(CODE_URL);
    expect(document.activeElement).toBe(field());
  });

  it('sends the tick when it was set', () => {
    askedForCode();
    click('input[type=checkbox]');
    send('123456');
    const request = http.expectOne(CODE_URL);
    expect(request.request.body.remember).toBeTrue();
    request.flush({ username: 'ana', is_admin: false });
  });

  it('selects a wrong code again, and speaks of the clocks only then', () => {
    askedForCode(240);
    expect(page.textContent).not.toContain('clocks');
    send('123456');
    answer(CODE_URL, 401, WRONG);
    expect(text('.error')).toBe(WRONG.detail);
    expect(text('.hint')).toContain('differ by about 4 minutes');
    expect(field().getAttribute('aria-invalid')).toBe('true');
    expectSelected();

    click('button[type=submit]');
    expect(text('.error')).toBeUndefined();
    answer(CODE_URL, 401, WRONG);
    expectSelected();
  });

  it('does not blame the clocks for a wrong paper code', () => {
    askedForCode(240);
    click('.other-code');
    send('7K2M-Q9ZT-4B6H');
    answer(CODE_URL, 401, { code: 'wrong_code', detail: 'That code is not right, or it was used already.' });
    expect(text('.error')).toBe('That code is not right, or it was used already.');
    expect(text('.hint')).toBeUndefined();
  });

  it('changes to a paper code and back, each time with an empty field', () => {
    askedForCode();
    send('123456');
    answer(CODE_URL, 401, WRONG);
    click('.other-code');
    expect(text('mat-card-title')).toBe('Paper code');
    expect(text('mat-label')).toBe('Paper code');
    expect(text('.other-code')).toBe('Use your phone instead');
    expect(text('.error')).toBeUndefined();
    expect(field().inputMode).toBe('text');
    expect(document.activeElement).toBe(field());
    click('.other-code');
    expect(text('mat-label')).toBe('6-digit code');
    expect(field().inputMode).toBe('numeric');
  });

  it('sends one code at a time and cannot be left meanwhile', () => {
    askedForCode();
    send('123456');
    page.querySelector('form')!.dispatchEvent(new Event('submit'));
    for (const button of Array.from(page.querySelectorAll('button'))) {
      expect(button.disabled).withContext(button.textContent ?? '').toBeTrue();
    }
    answer(CODE_URL, 401, WRONG); // expectOne: there was no second request
    expect(page.querySelector<HTMLButtonElement>('.start-again')!.disabled).toBeFalse();
  });

  it('goes back to the password when the sign-in has ended, and keeps the username', () => {
    askedForCode();
    send('123456');
    answer(CODE_URL, 401, { code: 'sign_in_expired', detail: 'This sign-in has ended. Enter your password again.' });
    expect(text('.error-message')).toBe('This sign-in has ended. Enter your password again.');
    expect(fixture.componentInstance.form.value).toEqual({ username: 'ana', password: '' });
    expect(document.activeElement).toBe(page.querySelector('input[type=password]'));
  });

  it('starts again without a message', () => {
    askedForCode();
    click('.start-again');
    expect(page.querySelector('app-code-step')).toBeNull();
    expect(text('.error-message')).toBeUndefined();
    expect(document.activeElement).toBe(page.querySelector('input[type=password]'));
  });

  const refusals: [number, object, string][] = [
    [429, { code: 'too_many_attempts', detail: 'Too many wrong codes. Use a paper code, or try again later.' },
      'Too many wrong codes. Use a paper code, or try again later.'],
    [409, { code: 'second_step_unreadable', detail: 'The manager can no longer check phone codes for this account.' },
      'The manager can no longer check phone codes for this account.'],
    [502, {}, 'Signing in failed.'],
  ];
  for (const [status, body, shown] of refusals) {
    it(`shows a ${status} in the step and says nothing of the clocks`, () => {
      askedForCode(240);
      send('123456');
      answer(CODE_URL, status, body);
      expect(text('.error')).toBe(shown);
      expect(text('.hint')).toBeUndefined();
      expectSelected();
    });
  }
});
