// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { MatDialog } from '@angular/material/dialog';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { Subject, of } from 'rxjs';
import { AccountSettings } from '../../core/services/user-admin.service';
import { NEW_SETTINGS, SETTINGS_URL } from '../users/users.fixtures';
import { AccountSettingsComponent, NO_APPROVAL_WARNING } from './account-settings.component';

describe('AccountSettingsComponent (UR-WEB-5, #883)', () => {
  let fixture: ComponentFixture<AccountSettingsComponent>;
  let http: HttpTestingController;
  let dialog: jasmine.SpyObj<MatDialog>;
  let el: HTMLElement;

  beforeEach(() => {
    dialog = jasmine.createSpyObj('MatDialog', ['open']);
    TestBed.configureTestingModule({
      imports: [AccountSettingsComponent, NoopAnimationsModule],
      providers: [provideHttpClient(), provideHttpClientTesting(), { provide: MatDialog, useValue: dialog }],
    });
    http = TestBed.inject(HttpTestingController);
  });

  function render(settings: Partial<AccountSettings> = {}): void {
    fixture = TestBed.createComponent(AccountSettingsComponent);
    fixture.detectChanges();
    answerRead(settings);
    el = fixture.nativeElement;
  }

  afterEach(() => http.verify());

  const answerRead = (settings: Partial<AccountSettings>): void => {
    http.expectOne({ url: SETTINGS_URL, method: 'GET' }).flush({ ...NEW_SETTINGS, ...settings });
    fixture.detectChanges();
  };
  const put = () => http.expectOne({ url: SETTINGS_URL, method: 'PUT' });
  const toggle = (name: string): HTMLElement => el.querySelector(`.${name}-toggle button`)!;
  const isOn = (name: string): boolean => toggle(name).getAttribute('aria-checked') === 'true';
  const press = (element: HTMLElement): void => { element.click(); fixture.detectChanges(); };
  const answer = (sure: boolean): void => { dialog.open.and.returnValue({ afterClosed: () => of(sure) } as never); };
  const saved = (): string[] => Array.from(el.querySelectorAll('.saved')).map(text => text.textContent!);
  const type = (text: string): void => {
    const box = el.querySelector('#scene-limit-field') as HTMLInputElement;
    box.value = text;
    box.dispatchEvent(new Event('input'));
    fixture.detectChanges();
  };

  it('reads the settings before it writes, so only the pressed switch differs from what others set', () => {
    render();
    press(toggle('signup'));
    answerRead({ user_scene_limit_gb: 50 }); // another admin set it meanwhile
    const req = put();
    expect(req.request.body).toEqual({ signup_enabled: true, signup_needs_approval: true, user_scene_limit_gb: 50 });
    expect(toggle('approval').getAttribute('aria-disabled')).toBe('true'); // one change at a time
    req.flush(req.request.body);
    fixture.detectChanges();
    expect(saved()).toEqual(['Saved', '', '']);
    expect(isOn('signup')).toBeTrue();
  });

  it('puts a refused switch back and says why', () => {
    render();
    press(toggle('signup'));
    expect(isOn('signup')).toBeTrue();
    answerRead({});
    put().flush({ code: 'busy', detail: 'Settings are being changed. Try again.' }, { status: 409, statusText: 'x' });
    fixture.detectChanges();
    expect(isOn('signup')).toBeFalse();
    expect(el.querySelector('.problem')!.textContent).toContain('Settings are being changed. Try again.');
    expect(saved()).toEqual(['', '', '']);
  });

  it('UR-SI-6: a 403 puts the switch back too, and the interceptor says why', () => {
    render();
    press(toggle('signup'));
    http.expectOne(SETTINGS_URL).flush({ code: 'not_admin', detail: 'x' }, { status: 403, statusText: 'x' });
    fixture.detectChanges();
    expect(isOn('signup')).toBeFalse();
    expect(el.querySelector('.problem')!.textContent!.trim()).toBe('');
  });

  it('asks with the warning before it lets people in without an admin, and shows it as long as that is so', () => {
    render();
    const closed = new Subject<boolean>();
    dialog.open.and.returnValue({ afterClosed: () => closed } as never);
    press(toggle('approval'));
    closed.next(false);
    fixture.detectChanges();
    expect(isOn('approval')).toBeTrue();
    expect((dialog.open.calls.mostRecent().args[1]!.data as { message: string }).message).toBe(NO_APPROVAL_WARNING);
    expect(NO_APPROVAL_WARNING).toContain("checked, not sandboxed, and run as the render machines' own account");
    answer(true);
    press(toggle('approval'));
    answerRead({});
    const req = put();
    expect(req.request.body.signup_needs_approval).toBeFalse();
    expect(el.querySelector('.approval-warning')).toBeNull();
    req.flush(req.request.body);
    fixture.detectChanges();
    expect(el.querySelector('.approval-warning')!.textContent).toBe(NO_APPROVAL_WARNING);
  });

  it('asks the same when sign-up is turned on while nobody has to be accepted', () => {
    render({ signup_needs_approval: false });
    answer(false);
    press(toggle('signup'));
    expect(dialog.open).toHaveBeenCalledTimes(1);
  });

  it('asks also when only the fresh read shows that the change lets everybody in', () => {
    render();
    const closed = new Subject<boolean>();
    dialog.open.and.returnValue({ afterClosed: () => closed } as never);
    press(toggle('signup'));
    expect(dialog.open).not.toHaveBeenCalled();
    answerRead({ signup_needs_approval: false }); // another admin turned it off meanwhile
    expect(dialog.open).toHaveBeenCalledTimes(1);
    closed.next(false);
    closed.complete();
    fixture.detectChanges();
    http.expectNone({ url: SETTINGS_URL, method: 'PUT' });
    expect(isOn('signup')).toBeFalse();
    expect(saved()).toEqual(['', '', '']);

    dialog.open.and.returnValue({ afterClosed: () => of(true) } as never);
    press(toggle('signup')); // the page knows it now: one question, before the read
    answerRead({ signup_needs_approval: false });
    expect(dialog.open).toHaveBeenCalledTimes(2);
    put().flush({ ...NEW_SETTINGS, signup_enabled: true, signup_needs_approval: false });
  });

  it('keeps what was typed while the limit before it was being saved', () => {
    render();
    type('20');
    press(el.querySelector('.save')!);
    answerRead({});
    type('200');
    put().flush({ ...NEW_SETTINGS, user_scene_limit_gb: 20 });
    fixture.detectChanges();
    expect((el.querySelector('#scene-limit-field') as HTMLInputElement).value).toBe('200');
    expect(el.querySelector('.save')).not.toBeNull();
  });

  it('offers Save only for a changed limit, and refuses what is no limit instead of removing it', () => {
    render({ user_scene_limit_gb: 20 });
    expect(el.querySelector('.save')).toBeNull();
    for (const text of ['0', 'abc', '1,000', '2.5', '1000001']) {
      type(text);
      expect(el.querySelector('.save')!.getAttribute('aria-disabled')).withContext(text).toBe('true');
      press(el.querySelector('.save')!);
    }
    http.expectNone(SETTINGS_URL);
    type('');
    press(el.querySelector('.save')!);
    answerRead({ user_scene_limit_gb: 20 });
    const req = put();
    expect(req.request.body.user_scene_limit_gb).toBeNull();
    req.flush(req.request.body);
    fixture.detectChanges();
    expect(el.querySelector('.save')).toBeNull();
    expect(saved()).toEqual(['', '', 'Saved']);
  });

  it('shows no switch while the settings are unknown, and reads them again when asked', async () => {
    render();
    fixture = TestBed.createComponent(AccountSettingsComponent);
    fixture.detectChanges();
    http.expectOne(SETTINGS_URL).flush(null, { status: 500, statusText: 'x' });
    fixture.detectChanges();
    el = fixture.nativeElement;
    expect(el.querySelector('mat-slide-toggle')).toBeNull();
    document.body.appendChild(el);
    (el.querySelector('.again') as HTMLElement).focus();
    press(el.querySelector('.again')!);
    answerRead({});
    await fixture.whenStable();
    expect(document.activeElement).toBe(el.querySelector('#sign-up-title')); // the button has gone
    expect(el.querySelectorAll('mat-slide-toggle').length).toBe(2);
  });
});
