// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { SetupApiService } from './setup-api.service';
import { FormHarness } from './setup-form.fixture';

const SECTION_TAGS = ['app-setup-manager-section', 'app-setup-cards', 'app-setup-admin-section', 'app-setup-page-password',
  'app-setup-data-folder-section', 'app-setup-server-section', 'app-setup-database-fields'];

describe('SetupFormComponent', () => {
  let api: jasmine.SpyObj<SetupApiService>;
  let h: FormHarness;

  beforeEach(() => {
    api = jasmine.createSpyObj('SetupApiService', ['submit', 'clearSession']);
    h = new FormHarness(api);
  });

  /** FR-LN-6, #348: the full reason after the token, under a label that does not repeat it. */
  it('#348 shows the full last_failure reason once, with no doubled prefix, before the first step', () => {
    h.form.last_failure = 'First start failed: the admin password is too short';
    h.show('computer');
    expect(h.text('.last-failure').trim())
      .toBe('The last start ended with this error: First start failed: the admin password is too short');
    h.click('.next-step');
    expect(h.find('.last-failure')).toBeNull();
  });

  /** FR-WZ-3: the advanced mode has everything of the chosen mode. */
  it('shows all parts of the chosen mode on one page in the advanced mode', () => {
    const shown = () => SECTION_TAGS.filter(tag => h.find(tag) !== null);
    h.show('advanced');
    expect(shown()).toEqual(SECTION_TAGS.slice(1));
    expect(h.find('input[name=worker-name]')).not.toBeNull();

    h.form.mode = 'worker';
    h.fixture.detectChanges();
    expect(shown()).toEqual(SECTION_TAGS.filter(tag => !/admin|server|database/.test(tag)));
    h.form.mode = 'manager';
    h.fixture.detectChanges();
    expect(shown()).toEqual(SECTION_TAGS.filter(tag => !/manager|cards|page-password/.test(tag)));
  });

  /** FR-AL-2: the form's own value is shown, and a change is what the submit sends. */
  it('FR-AL-2 shows start at login as the form has it and changes the form', async () => {
    h.show('computer');
    await h.fixture.whenStable();
    h.fixture.detectChanges();
    const box = h.find('.start-at-login input') as HTMLInputElement;
    expect(box.checked).toBeTrue();
    box.click();
    expect(h.form.launcher.start_at_login).toBeFalse();
  });

  it('#882 goes step by step, only as far as nothing is missing, with the focus on the heading', () => {
    h.form.admin.username = '';
    h.show('computer');
    expect(document.activeElement).toBe(h.find('h2'));
    h.click('.next-step');
    h.click('.next-step');
    expect(h.places).toEqual(['cards', 'account']);
    expect(h.text('.needs')).toBe('');

    h.click('.next-step');
    expect(h.places.length).toBe(2);
    expect(h.text('.needs')).toBe('Still needed: a username.');
    h.form.admin.username = 'ada';
    h.click('.next-step');
    expect(h.places[2]).toBe('check');
    expect(document.activeElement).toBe(h.find('h2'));
    expect(h.text('.next-step').trim()).toBe('Finish setup');
    expect(document.querySelectorAll('app-step-list li.done').length).toBe(3);
  });

  it('#882 lets nobody jump to a step that was not shown for the new choice', () => {
    h.show('check');
    const open = () => Array.from(h.fixture.nativeElement.querySelectorAll('app-step-list button:not(:disabled)')).length;
    expect(open()).toBe(3);
    h.show('computer');
    h.form.mode = 'worker';
    h.fixture.detectChanges();
    expect(open()).toBe(0);
  });

  /** #882: the address would else name a step that appears in the middle of typing what is missing. */
  it('names the step that is really shown when the wanted one cannot be yet', async () => {
    h.form.admin.password = '';
    h.show('check');
    await h.fixture.whenStable();
    expect(h.places).toEqual(['account']);
    h.form.admin.password = 'pw-admin';
    h.fixture.detectChanges();
    expect(h.find('app-setup-admin-section')).not.toBeNull();
  });

  it('#882 changes between the two ways with the same entries, the same step and the focus on the button', () => {
    h.show('account');
    h.find('.mode-switch')!.focus();
    h.click('.mode-switch');
    expect(h.component.advanced).toBeTrue();
    expect(document.activeElement).toBe(h.find('.mode-switch'));
    h.form.admin.username = 'grace';
    h.click('.mode-switch');
    expect(h.places).toEqual(['advanced', 'account']);
    expect(document.activeElement).toBe(h.find('.mode-switch'));
    expect(h.component.form.admin.username).toBe('grace');
  });
});
