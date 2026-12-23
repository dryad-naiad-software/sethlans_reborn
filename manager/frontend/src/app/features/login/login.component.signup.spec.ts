// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ActivatedRoute, convertToParamMap, provideRouter } from '@angular/router';
import { LoginComponent } from './login.component';

describe('LoginComponent sign-up link (UR-WEB-3)', () => {
  let http: HttpTestingController;

  function render(answer: { enabled: boolean; needs_approval: boolean } | 'error') {
    TestBed.configureTestingModule({
      imports: [LoginComponent],
      providers: [
        provideHttpClient(), provideHttpClientTesting(), provideRouter([]),
        { provide: ActivatedRoute, useValue: { snapshot: { queryParamMap: convertToParamMap({}) } } },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    const fixture = TestBed.createComponent(LoginComponent);
    fixture.detectChanges();
    const req = http.expectOne('/api/auth/signup/');
    expect(req.request.method).toBe('GET');
    if (answer === 'error') {
      req.flush('x', { status: 500, statusText: 'Server Error' });
    } else {
      req.flush(answer);
    }
    fixture.detectChanges();
    return fixture;
  }

  afterEach(() => http.verify());

  it('UR-WEB-3: shows "Create an account" while sign-up is on', () => {
    const link = render({ enabled: true, needs_approval: true }).nativeElement.querySelector('a.signup-link');
    expect(link.textContent).toContain('Create an account');
    expect(link.getAttribute('href')).toBe('/signup');
  });

  it('UR-WEB-3: hides the link while sign-up is off', () => {
    const el = render({ enabled: false, needs_approval: true }).nativeElement;
    expect(el.querySelector('a.signup-link')).toBeNull();
  });

  it('UR-WEB-3: hides the link when the state cannot be read', () => {
    expect(render('error').nativeElement.querySelector('a.signup-link')).toBeNull();
  });
});
