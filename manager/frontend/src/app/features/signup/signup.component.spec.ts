// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { WAITING_FOR_APPROVAL_TEXT } from '../../core/services/approval-text';
import { SignupComponent } from './signup.component';

const URL = '/api/auth/signup/';

describe('SignupComponent (UR-WEB-3)', () => {
  let fixture: ComponentFixture<SignupComponent>;
  let http: HttpTestingController;
  let el: HTMLElement;

  beforeEach(() => {
    TestBed.configureTestingModule({
      imports: [SignupComponent, NoopAnimationsModule],
      providers: [provideHttpClient(), provideHttpClientTesting(), provideRouter([])],
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(SignupComponent);
    fixture.detectChanges();
    http.expectOne('/api/auth/signup/').flush({ enabled: true, needs_approval: true });
    fixture.detectChanges();
    el = fixture.nativeElement;
  });

  afterEach(() => http.verify());

  function submit(email = ''): void {
    fixture.componentInstance.form.setValue({ username: 'newbie', password: 'a-good-pass-1', email });
    fixture.componentInstance.submit();
    fixture.detectChanges();
  }

  const text = (selector: string): string => el.querySelector(selector)?.textContent?.trim() ?? '';

  it('UR-WEB-3: while sign-up is off the page says so and shows no form', () => {
    const off = TestBed.createComponent(SignupComponent);
    off.detectChanges();
    http.expectOne('/api/auth/signup/').flush({ enabled: false, needs_approval: true });
    off.detectChanges();
    expect(off.nativeElement.querySelector('.off-text').textContent).toContain('Sign-up is not available.');
    expect(off.nativeElement.querySelector('form')).toBeNull();
  });

  it('UR-WEB-3: if the state cannot be read the form still shows', () => {
    const open = TestBed.createComponent(SignupComponent);
    open.detectChanges();
    http.expectOne('/api/auth/signup/').flush('x', { status: 500, statusText: 'Server Error' });
    open.detectChanges();
    expect(open.nativeElement.querySelector('form')).not.toBeNull();
  });

  it('UR-WEB-3: posts username and password, and leaves out an empty email', () => {
    submit();
    const req = http.expectOne(URL);
    expect(req.request.method).toBe('POST');
    expect(req.request.body).toEqual({ username: 'newbie', password: 'a-good-pass-1' });
    req.flush({ state: 'pending' });
  });

  it('UR-WEB-3: sends the email when one is typed', () => {
    submit(' me@example.org ');
    const req = http.expectOne(URL);
    expect(req.request.body.email).toBe('me@example.org');
    req.flush({ state: 'pending' });
  });

  it('UR-WEB-3: state pending shows the waiting text of the sign-in refusal and no form', () => {
    submit();
    http.expectOne(URL).flush({ state: 'pending' });
    fixture.detectChanges();
    expect(text('.pending-text')).toContain(WAITING_FOR_APPROVAL_TEXT);
    expect(el.querySelector('form')).toBeNull();
  });

  it('UR-WEB-3: state active tells the person to sign in (the 201 does not sign anyone in)', () => {
    submit();
    http.expectOne(URL).flush({ state: 'active' });
    fixture.detectChanges();
    expect(text('.active-text')).toContain('sign in');
    expect(el.querySelector('a.login-link')!.getAttribute('href')).toBe('/login');
  });

  it('UR-WEB-3: 400 field errors show under their fields and the input stays', () => {
    submit();
    http.expectOne(URL).flush(
      { username: ['That name is taken.'], password: ['Too short.'] }, { status: 400, statusText: 'Bad Request' });
    fixture.detectChanges();
    expect(text('.username-error')).toBe('That name is taken.');
    expect(text('.password-error')).toBe('Too short.');
    expect(fixture.componentInstance.form.value.username).toBe('newbie');
    expect(el.querySelector('.form-error')).toBeNull();
  });

  for (const [status, code, detail] of [
    [404, 'signup_off', 'Signing up is not available.'],
    [429, 'too_many_attempts', 'Too many attempts from this address. Try again later.'],
  ] as [number, string, string][]) {
    it(`UR-WEB-3: ${status} shows the refusal's detail`, () => {
      submit();
      http.expectOne(URL).flush({ code, detail }, { status, statusText: 'x' });
      fixture.detectChanges();
      expect(text('.form-error')).toBe(detail);
      expect(fixture.componentInstance.submitting).toBe(false);
    });
  }

  it('UR-WEB-3: a refusal without a body still reads as a sentence', () => {
    submit();
    http.expectOne(URL).flush('oops', { status: 500, statusText: 'Server Error' });
    fixture.detectChanges();
    expect(text('.form-error')).toContain('Signing up failed');
  });
});
