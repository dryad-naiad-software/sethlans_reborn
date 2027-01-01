// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Location } from '@angular/common';
import { TestBed } from '@angular/core/testing';
import { MatDialog } from '@angular/material/dialog';
import { Router, provideRouter } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { of, throwError } from 'rxjs';
import { SetupApiService } from './setup-api.service';
import { dropDraft } from './setup-draft';
import { SetupPageComponent } from './setup-page.component';
import { finishInfo, setupForm } from './setup.fixtures';
import { SetupFailure, SetupForm, SetupHealth } from './setup.types';

// Health's fixed last_failure summaries (#348), shown exactly as they are.
const FIRST_START = "The manager's first start failed. Enter the setup token to see why.";
const DID_NOT_START = 'The manager did not start. Enter the setup token to see why.';
const EXIT_CODE = 'The manager stopped with exit code 3';

function failure(status: number, message: string): SetupFailure {
  return { status, code: status === 403 ? 'not_authenticated' : 'x', message, fields: {}, codes: {} };
}

describe('SetupPageComponent', () => {
  let page: SetupPageComponent;
  let api: jasmine.SpyObj<SetupApiService>;

  beforeEach(async () => {
    dropDraft();
    api = jasmine.createSpyObj('SetupApiService', ['health', 'form', 'clearSession']);
    TestBed.configureTestingModule({
      providers: [{ provide: SetupApiService, useValue: api },
        provideRouter([{ path: 'setup', component: SetupPageComponent }])],
    }).overrideComponent(SetupPageComponent, { set: { template: '' } });
    api.health.and.returnValue(of({ mode: 'setup', boot_id: 'b' }));
    sessionStorage.setItem('sethlans.setup.alone', 'false');
    // The steps are driven through the class; the child steps have their own specs.
    TestBed.inject(Router).setUpLocationChangeListener(); // for Back and Forward
    page = await (await RouterTestingHarness.create()).navigateByUrl('/setup', SetupPageComponent);
  });

  afterEach(() => {
    dropDraft();
    sessionStorage.removeItem('sethlans.setup.alone');
  });

  const moved = () => new Promise(resolve => setTimeout(resolve)); // the router's navigation
  const address = () => TestBed.inject(Router).url;

  async function open(form = setupForm(), bootId = 'b'): Promise<SetupForm> {
    api.form.and.returnValue(of(form));
    api.health.and.returnValue(of({ mode: 'setup', boot_id: bootId }));
    page.loadForm();
    await moved();
    return page.form!;
  }

  /** FR-WZ-10, FR-WZ-8: the first health answer picks the first step. */
  const starts: { why: string; health: SetupHealth | null; step: string; notice: string }[] = [
    { why: 'the manager is running', health: { mode: 'normal', boot_id: 'b' }, step: 'normal', notice: '' },
    { why: 'setup mode', health: { mode: 'setup', boot_id: 'b' }, step: 'token', notice: '' },
    { why: '#348 setup mode after a failed start: the summary as it is, no prefix',
      health: { mode: 'setup', boot_id: 'b', last_failure: FIRST_START }, step: 'token', notice: FIRST_START },
    { why: '#348 setup mode after an exit code: the summary as it is, no prefix',
      health: { mode: 'setup', boot_id: 'b', last_failure: EXIT_CODE }, step: 'token', notice: EXIT_CODE },
    { why: 'setup mode with last_failure null', health: { mode: 'setup', boot_id: 'b', last_failure: null },
      step: 'token', notice: '' },
    { why: 'no health answer', health: null, step: 'token', notice: '' },
  ];
  for (const c of starts) {
    it(`starts on the right step: ${c.why}`, () => {
      api.health.and.returnValue(c.health ? of(c.health) : throwError(() => failure(0, 'x')));
      page.ngOnDestroy();
      page.ngOnInit();
      expect(page.step).toBe(c.step as SetupPageComponent['step']);
      expect(page.notice).toBe(c.notice);
    });
  }

  /** FR-WZ-1, FR-WZ-8: the form arrives with the current boot_id for the finish page. */
  it('shows the form with the boot_id read alongside it', () => {
    const form = setupForm();
    api.form.and.returnValue(of(form));
    api.health.and.returnValue(of({ mode: 'setup', boot_id: 'current' }));
    page.loadForm();
    expect(page.step).toBe('form');
    expect(page.form).toBe(form);
    expect(page.bootId).toBe('current');
  });

  /** FR-SM-3: a lost session (403) goes back to the token; anything else is shown. */
  const loads: { why: string; failure: SetupFailure; step: string; notice: string; cleared: number }[] = [
    { why: '403', failure: failure(403, 'Enter the setup token first.'), step: 'token',
      notice: 'The setup session ended; enter the setup token again.', cleared: 1 },
    { why: '500', failure: failure(500, 'The setup server answered 500.'), step: 'broken',
      notice: 'The form could not be read: The setup server answered 500.', cleared: 0 },
  ];
  for (const c of loads) {
    it(`handles a form read failure: ${c.why}`, () => {
      api.form.and.returnValue(throwError(() => c.failure));
      api.health.and.returnValue(of({ mode: 'setup', boot_id: 'b' }));
      page.loadForm();
      expect(page.step).toBe(c.step as SetupPageComponent['step']);
      expect(page.notice).toBe(c.notice);
      expect(api.clearSession).toHaveBeenCalledTimes(c.cleared);
    });
  }

  /** FR-WZ-8, #348: setup mode back with a new process: token step with the summary as it is. */
  it('#348 goes back to the token with the health summary, not prefixed, when setup mode is back', () => {
    page.finished(finishInfo());
    expect(page.step).toBe('finish');

    page.setupAgain(DID_NOT_START);

    expect(api.clearSession).toHaveBeenCalled();
    expect(page.step).toBe('token');
    expect(page.finish).toBeNull();
    expect(page.notice).toBe(DID_NOT_START);
  });

  it('#882 starts with the first step, and the address names each one', async () => {
    await open();
    expect(page.place).toBe('computer');
    expect(address()).toBe('/setup?step=computer');
    page.go('cards');
    await moved();
    expect(page.place).toBe('cards');
    TestBed.inject(Location).back();
    await moved();
    expect(page.place).toBe('computer');
  });

  /** #882: Back from the first step asks before the page is left; "Cancel" returns to the step. */
  for (const leave of [true, false]) {
    it(`asks before Back leaves the setup (leave: ${leave})`, async () => {
      const dialog = spyOn(TestBed.inject(MatDialog), 'open').and.returnValue({ afterClosed: () => of(leave) } as never);
      const location = TestBed.inject(Location);
      await open();
      const back = spyOn(location, 'back').and.callThrough();
      const forward = spyOn(location, 'forward').and.callThrough();
      location.back();
      await moved();
      await moved();
      expect(dialog).toHaveBeenCalledTimes(1);
      expect([back.calls.count(), forward.calls.count()]).toEqual(leave ? [2, 0] : [1, 1]);
      if (!leave) expect(address()).toBe('/setup?step=computer');
    });
  }

  it('#882 does not ask in a tab that has nothing to go back to', async () => {
    sessionStorage.setItem('sethlans.setup.alone', 'true');
    const dialog = spyOn(TestBed.inject(MatDialog), 'open');
    await open();
    TestBed.inject(Location).back();
    await moved();
    await moved();
    expect(dialog).not.toHaveBeenCalled();
    expect(address()).toBe('/setup?step=computer');
  });

  it('#882 comes back to the same step with everything, passwords too, after a lost session', async () => {
    const form = await open();
    form.admin.password = 'pw-admin';
    page.confirm.admin = 'pw-admin';
    page.go('account');
    await moved();
    page.lost('The setup session ended.');
    expect(page.step).toBe('token');
    expect(page.notice).toBe('The setup session ended.');

    const again = await open();
    expect(page.place).toBe('account');
    expect(again.admin.password).toBe('pw-admin');
    expect(page.confirm.admin).toBe('pw-admin');
    expect(page.note).toBe('');
  });

  it('#882 keeps the entries over a reload and says that the passwords are gone', async () => {
    (await open()).admin.username = 'ada';
    page.keepEntries();
    const again = await open();
    expect(again.admin.username).toBe('ada');
    expect(page.note).toContain('Only passwords and keys');
  });

  /** #936: an old address (`?step=advanced`) gives way to the first step that is not done. */
  for (const c of [{ why: 'nothing entered', entered: false, place: 'computer' }, { why: 'entries of before', entered: true, place: 'check' }]) {
    it(`does not open a step it does not know (${c.why})`, async () => {
      if (c.entered) {
        await open();
        page.keepEntries();
        page.form = null;
        page.step = 'token';
      }
      await TestBed.inject(Router).navigateByUrl('/setup?step=advanced');
      await open();
      // The form itself goes on from 'check' to the first step that needs something.
      expect(page.place).toBe(c.place as never);
      expect(address()).toBe(`/setup?step=${c.place}`);
    });
  }

  it('#936 keeps "More settings" open over a reload', async () => {
    await open();
    expect(page.more).toBeFalse();
    page.more = true;
    page.keepEntries();
    page.more = false;
    await open();
    expect(page.more).toBeTrue();
  });

  it('#882 starts afresh when the setup program was started again', async () => {
    (await open()).admin.username = 'ada';
    page.keepEntries();
    page.go('account');
    await moved();
    const again = await open(setupForm(), 'other');
    expect(again.admin.username).toBe('');
    expect(address()).toBe('/setup?step=computer');
  });

  it('#882 says why everything is gone when the setup program was started again during a lost session', async () => {
    (await open()).admin.username = 'ada';
    page.lost('The setup session ended.');
    expect((await open(setupForm(), 'other')).admin.username).toBe('');
    expect(page.note).toBe('Setup was started again in the meantime, so please enter everything once more.');
  });

  it('#882 forgets the entries at the end', async () => {
    await open();
    page.keepEntries();
    page.finished(finishInfo());
    page.keepEntries();
    await moved();
    expect(sessionStorage.getItem('sethlans.setup')).toBeNull();
    expect(address()).toBe('/setup');
  });
});
