// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { MatSnackBar } from '@angular/material/snack-bar';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { AccountSettingsComponent, NO_APPROVAL_WARNING } from './account-settings.component';
import { SETTINGS_URL } from './users.fixtures';

describe('AccountSettingsComponent (UR-WEB-5)', () => {
  let fixture: ComponentFixture<AccountSettingsComponent>;
  let http: HttpTestingController;
  let snack: jasmine.SpyObj<MatSnackBar>;
  let el: HTMLElement;

  function render(settings = { signup_enabled: false, signup_needs_approval: true, user_scene_limit_gb: null as number | null }) {
    snack = jasmine.createSpyObj('MatSnackBar', ['open']);
    TestBed.configureTestingModule({
      imports: [AccountSettingsComponent, NoopAnimationsModule],
      providers: [provideHttpClient(), provideHttpClientTesting(), { provide: MatSnackBar, useValue: snack }],
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(AccountSettingsComponent);
    fixture.detectChanges();
    http.expectOne(SETTINGS_URL).flush(settings);
    fixture.detectChanges();
    el = fixture.nativeElement;
  }

  afterEach(() => http.verify());

  it('UR-WEB-5: loads the three settings into the form', () => {
    render({ signup_enabled: true, signup_needs_approval: false, user_scene_limit_gb: 50 });
    expect(fixture.componentInstance.form.getRawValue())
      .toEqual({ signup_enabled: true, signup_needs_approval: false, user_scene_limit_gb: 50 });
  });

  it('UR-WEB-5: turning approval off shows the checked-not-sandboxed warning, and on hides it again', () => {
    render();
    fixture.componentInstance.form.controls.signup_needs_approval.setValue(false);
    fixture.detectChanges();
    const warning = el.querySelector('.approval-warning')!.textContent!;
    expect(warning).toBe(NO_APPROVAL_WARNING);
    expect(warning).toContain('checked, not sandboxed');
    expect(warning).toContain("render machines' own account");
    fixture.componentInstance.form.controls.signup_needs_approval.setValue(true);
    fixture.detectChanges();
    expect(el.querySelector('.approval-warning')).toBeNull();
  });

  it('UR-WEB-5: Save puts all three settings; a blank limit is null (no limit)', () => {
    render({ signup_enabled: false, signup_needs_approval: true, user_scene_limit_gb: 20 });
    fixture.componentInstance.form.setValue({ signup_enabled: true, signup_needs_approval: true, user_scene_limit_gb: null });
    fixture.componentInstance.save();
    const req = http.expectOne(SETTINGS_URL);
    expect(req.request.method).toBe('PUT');
    expect(req.request.body).toEqual({ signup_enabled: true, signup_needs_approval: true, user_scene_limit_gb: null });
    req.flush(req.request.body);
    expect(snack.open).toHaveBeenCalled();
  });

  it('UR-WEB-5: a limit under 1 GB cannot be saved', () => {
    render();
    fixture.componentInstance.form.controls.user_scene_limit_gb.setValue(0);
    expect(fixture.componentInstance.form.invalid).toBe(true);
    fixture.componentInstance.save();
    http.expectNone(SETTINGS_URL);
  });

  it('UR-WEB-5, UR-SI-6: a refused save (409) shows the refusal detail and keeps the form', () => {
    render();
    fixture.componentInstance.form.controls.signup_enabled.setValue(true);
    fixture.componentInstance.save();
    http.expectOne(SETTINGS_URL).flush({ code: 'busy', detail: 'Settings are being changed. Try again.' },
      { status: 409, statusText: 'x' });
    fixture.detectChanges();
    expect(el.querySelector('.settings-error')!.textContent).toContain('Settings are being changed. Try again.');
    expect(fixture.componentInstance.form.value.signup_enabled).toBe(true);
  });

  it('UR-WEB-5, UR-SI-6: a 403 on save shows no inline line (the interceptor speaks)', () => {
    render();
    fixture.componentInstance.save();
    http.expectOne(SETTINGS_URL).flush({ code: 'not_admin', detail: 'Only an administrator may do this.' },
      { status: 403, statusText: 'x' });
    fixture.detectChanges();
    expect(el.querySelector('.settings-error')).toBeNull();
    expect(fixture.componentInstance.saving).toBe(false);
  });

  it('UR-WEB-5, UR-SI-6: a 403 on load shows no inline line either', () => {
    snack = jasmine.createSpyObj('MatSnackBar', ['open']);
    TestBed.configureTestingModule({
      imports: [AccountSettingsComponent, NoopAnimationsModule],
      providers: [provideHttpClient(), provideHttpClientTesting(), { provide: MatSnackBar, useValue: snack }],
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(AccountSettingsComponent);
    fixture.detectChanges();
    http.expectOne(SETTINGS_URL).flush({ code: 'not_admin', detail: 'Only an administrator may do this.' },
      { status: 403, statusText: 'x' });
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('.settings-error')).toBeNull();
  });
});
