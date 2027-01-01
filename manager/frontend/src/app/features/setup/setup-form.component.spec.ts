// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { SetupApiService } from './setup-api.service';
import { FormHarness } from './setup-form.fixture';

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

  it('#936 says in the first step where files go and where that can be changed', () => {
    h.form.data_folder.low_space = true;
    h.show('computer');
    expect(h.text('.files').replace(/\s+/g, ' ').trim())
      .toBe('Files go to /srv/sethlans You can change this in the last step, under "More settings".');
    expect(h.find('.files button')).toBeNull();
    expect(h.text('form')).toContain('There is little space left on that drive');
  });

  it('#936 keeps "More settings" open over a step back', async () => {
    h.show('check');
    const box = () => h.find('app-setup-more-settings details') as HTMLDetailsElement;
    expect(box().open).toBeFalse();
    const toggled = new Promise(resolve => box().addEventListener('toggle', resolve, { once: true }));
    h.click('app-setup-more-settings summary');
    await toggled;
    h.click('.back-step');
    expect(box()).toBeNull();
    h.click('.next-step');
    expect(box().open).toBeTrue();
  });
});
