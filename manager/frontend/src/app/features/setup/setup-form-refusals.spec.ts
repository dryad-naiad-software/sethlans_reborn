// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { of, throwError } from 'rxjs';
import { SetupApiService } from './setup-api.service';
import { FormHarness, failure } from './setup-form.fixture';
import { finishInfo } from './setup.fixtures';
import { SetupFailure } from './setup.types';

describe('SetupFormComponent, the submit', () => {
  let api: jasmine.SpyObj<SetupApiService>;
  let h: FormHarness;

  beforeEach(() => {
    api = jasmine.createSpyObj('SetupApiService', ['submit', 'clearSession']);
    h = new FormHarness(api);
  });

  /** FR-WZ-2, #882: a 400 opens the step of the first refused field, with the message and the focus there. */
  it('opens the step of a refused field', () => {
    api.submit.and.returnValue(throwError(() => failure(400, 'invalid', 'The setup server answered 400.', {
      'admin.username': ['Not allowed.'],
    })));
    h.show('check');
    h.click('.next-step');
    expect(h.places).toEqual(['account']);
    const field = document.activeElement as HTMLInputElement;
    expect(field.autocomplete).toBe('username');
    expect(document.getElementById(field.getAttribute('aria-describedby')!.split(' ').pop()!)!.textContent).toBe('Not allowed.');
    expect(h.text('[role=alert]')).toContain('Some fields need a change');
    // Another step does not repeat it.
    h.show('computer');
    expect(h.text('app-setup-form, form')).not.toContain('Some fields need a change');
  });

  it('#936 opens "More settings" for a refused field in it, with the message and the focus there', () => {
    api.submit.and.returnValue(throwError(() => failure(400, 'invalid', '', {
      'server.port': ['Port 8080 is in use.'], 'data_folder.path': ['Use an absolute path.'],
    })));
    h.show('check');
    h.click('.next-step');
    expect(h.places).toEqual([]);
    expect((h.find('app-setup-more-settings details') as HTMLDetailsElement).open).toBeTrue();
    expect(h.text('app-setup-server-section')).toContain('Port 8080 is in use.');
    expect(h.text('app-setup-data-folder-section')).toContain('Use an absolute path.');
    expect(h.text('[role=alert]')).toContain('Some fields need a change');
    // S4: field messages are not alerts; the one summary line is.
    expect(h.fixture.nativeElement.querySelectorAll('app-setup-field-errors [role=alert]').length).toBe(0);
    expect(h.find('app-setup-data-folder-section')!.contains(document.activeElement)).toBeTrue();
  });

  /** Review S4: a failure that belongs to no field moves the focus to the one role="alert" line. */
  it('focuses the alert after a 409', () => {
    api.submit.and.returnValue(throwError(() => failure(409, 'conflict', 'Setup is already being saved, or was saved.')));
    h.show('check');
    h.click('.next-step');
    const focused = document.activeElement as HTMLElement;
    expect(focused.getAttribute('role')).toBe('alert');
    expect(focused.textContent).toContain('Setup is already being saved');
  });

  it('#936 goes to an earlier refused step first, and has "More settings" open when the last one is back', () => {
    api.submit.and.returnValue(throwError(() => failure(400, 'invalid', '', {
      'admin.username': ['Not allowed.'], 'database.host': ['No answer.'],
    })));
    h.form.database.engine = 'mysql';
    h.show('check');
    h.click('.next-step');
    expect(h.places).toEqual(['account']);
    h.click('.next-step');
    expect((h.find('app-setup-more-settings details') as HTMLDetailsElement).open).toBeTrue();
    expect(h.text('app-setup-database-fields')).toContain('No answer.');
    expect(h.text('[role=alert]')).toContain('Some fields need a change');
  });

  it('#882 does not send anybody to a field when the reason belongs to none', () => {
    api.submit.and.returnValue(throwError(() => failure(400, 'invalid', '', { non_field_errors: ['The disk is full.'] })));
    h.show('check');
    h.click('.next-step');
    expect(h.text('[role=alert]').trim()).toBe('Nothing was finished. The reason is above.');
    expect(h.fixture.nativeElement.textContent).toContain('The disk is full.');
    expect(document.activeElement).toBe(h.find('[role=alert]'));
  });

  /** FR-WZ-3: errors left from a section the mode now hides are not shown. */
  it('does not show stale errors of a hidden section', () => {
    api.submit.and.returnValue(throwError(() => failure(400, 'invalid', '', {
      'server.port': ['Port 8080 is in use.'],
    })));
    h.show('check');
    h.click('.next-step');
    expect(h.fixture.nativeElement.textContent).toContain('Port 8080 is in use.');
    Object.assign(h.form.manager, { url: 'https://m:8080', enrollment_key: 'KEY-1' });
    h.form.worker.ui_password_set = true;
    h.form.mode = 'worker';
    h.fixture.detectChanges();
    expect(h.find('app-setup-more-settings')).not.toBeNull();
    expect(h.fixture.nativeElement.textContent).not.toContain('Port 8080 is in use.');
    expect(h.fixture.nativeElement.textContent).not.toContain('Some fields need a change');
  });

  /** FR-WZ-2: how each failed submit is shown. */
  const failures: { why: string; failure: SetupFailure; message: string; lost: boolean }[] = [
    { why: '403 not_authenticated goes back to the token',
      failure: failure(403, 'not_authenticated', 'Enter the setup token first.'), message: '', lost: true },
    { why: 'a refusal of the manager is shown on its field only',
      failure: failure(400, 'invalid_key', 'The key is wrong.', { 'manager.enrollment_key': ['The key is wrong.'] }),
      message: '', lost: false },
    { why: '500 shows its message', failure: failure(500, 'worker_failed', 'The worker program failed.'),
      message: 'The worker program failed.', lost: false },
  ];
  for (const c of failures) {
    it(`on submit failure: ${c.why}`, () => {
      api.submit.and.returnValue(throwError(() => c.failure));
      const lost = jasmine.createSpy('sessionLost');
      h.component.sessionLost.subscribe(lost);
      h.show('check');
      h.component.submit();
      expect(h.component.submitting).toBeFalse();
      expect(h.component.message).toBe(c.message);
      expect(api.clearSession).toHaveBeenCalledTimes(c.lost ? 1 : 0);
      expect(lost).toHaveBeenCalledTimes(c.lost ? 1 : 0);
      if (!c.lost) expect(h.component.errors).toEqual(c.failure.fields);
    });
  }

  /** FR-WZ-2, #882: a 200 hands the finish answer to the page; the page's password is the admin's when ticked. */
  for (const same of [true, false]) {
    it(`sends the entries once, with the page password (the same: ${same})`, () => {
      const info = finishInfo();
      api.submit.and.returnValue(of(info));
      const finished = jasmine.createSpy('finished');
      h.component.finished.subscribe(finished);
      Object.assign(h.confirm, { same, worker: 'pw-page' });
      h.form.worker.ui_password = 'pw-page';
      h.show('check');
      h.component.submit();
      expect(finished).toHaveBeenCalledOnceWith(info);
      expect(api.submit).toHaveBeenCalledTimes(1);
      const sent = api.submit.calls.mostRecent().args[0];
      expect(sent).toEqual({ ...h.form, worker: { ...h.form.worker, ui_password: same ? 'pw-admin' : 'pw-page' } });
      expect(h.form.worker.ui_password).toBe('pw-page');
    });
  }

  it("#882 gives the page a password field of its own when the admin's is refused for it", () => {
    api.submit.and.returnValue(throwError(() => failure(400, 'invalid', '', { 'worker.ui_password': ['No spaces at the ends.'] })));
    h.show('check');
    h.click('.next-step');
    expect(h.places).toEqual(['account']);
    expect(h.confirm.same).toBeFalse();
    expect(h.find('app-setup-page-password')!.contains(document.activeElement)).toBeTrue();
  });
});
