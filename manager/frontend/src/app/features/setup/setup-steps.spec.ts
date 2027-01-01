// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { setupCard, setupForm } from './setup.fixtures';
import { SetupStepId, passwordMismatch, placeOfErrors, stepNeeds, stepRefused, stepsFor } from './setup-steps';
import { PasswordConfirm, SetupForm, SetupMode } from './setup.types';

describe('setup-steps (#882)', () => {
  const steps: [SetupMode, SetupStepId[]][] = [
    ['manager', ['computer', 'account', 'check']],
    ['manager_worker', ['computer', 'cards', 'account', 'check']],
    ['worker', ['computer', 'manager', 'cards', 'password', 'check']],
  ];
  for (const [mode, expected] of steps) {
    it(`asks ${mode} only what it needs`, () => expect(stepsFor(mode)).toEqual(expected));
  }

  const places: { keys: string[]; mode: SetupMode; place: string | null }[] = [
    { keys: ['admin.username'], mode: 'manager_worker', place: 'account' },
    { keys: ['admin.username', 'worker.cards'], mode: 'manager_worker', place: 'cards' },
    { keys: ['worker.ui_password'], mode: 'manager_worker', place: 'account' },
    { keys: ['worker.ui_password'], mode: 'worker', place: 'password' },
    { keys: ['manager.enrollment_key'], mode: 'worker', place: 'manager' },
    { keys: ['launcher.start_at_login'], mode: 'manager', place: 'computer' },
    { keys: ['data_folder.path'], mode: 'worker', place: 'check' },
    { keys: ['worker.name'], mode: 'worker', place: 'check' },
    { keys: ['server.port'], mode: 'manager', place: 'check' },
    { keys: ['admin.username', 'database.host'], mode: 'manager', place: 'account' },
    // Left from an answer in another mode.
    { keys: ['server.port'], mode: 'worker', place: null },
    { keys: ['worker.name'], mode: 'manager', place: null },
    { keys: ['non_field_errors'], mode: 'manager', place: null },
  ];
  for (const c of places) {
    it(`opens ${c.place} for ${c.keys.join(' and ')} (${c.mode})`, () => {
      expect(placeOfErrors(Object.fromEntries(c.keys.map(key => [key, ['No.']])), c.mode)).toBe(c.place as never);
    });
  }

  it('#936 knows that the last step has refused fields too when an earlier one comes first', () => {
    const errors = { 'admin.username': ['No.'], 'database.host': ['No.'] };
    expect((['computer', 'account', 'check'] as const).map(step => stepRefused(errors, step, 'manager'))).toEqual([false, true, true]);
  });

  it('leaves a key with no message alone', () => {
    expect(placeOfErrors({ 'admin.username': [] }, 'manager')).toBeNull();
  });

  const GPU = setupCard();
  const needs: { why: string; step: SetupStepId; edit: (f: SetupForm, c: PasswordConfirm) => void; text: string }[] = [
    { why: 'an empty account', step: 'account', edit: () => undefined, text: 'Still needed: a username and a password.' },
    { why: 'an empty account with a page password of its own', step: 'account', edit: (_f, c) => { c.same = false; },
      text: "Still needed: a username, a password and a password for this computer's page." },
    { why: 'the kept admins of a manager', step: 'account', edit: f => { f.mode = 'manager'; f.admin.keep_existing = true; }, text: '' },
    { why: 'two different passwords', step: 'account', text: 'The admin passwords are not the same.',
      edit: (f, c) => { Object.assign(f.admin, { username: 'a', password: 'x' }); c.admin = 'y'; } },
    { why: 'a full account', step: 'account', text: '',
      edit: (f, c) => { Object.assign(f.admin, { username: 'a', password: 'x' }); c.admin = 'x'; } },
    { why: 'a stored page password', step: 'password', edit: f => { f.mode = 'worker'; f.worker.ui_password_set = true; }, text: '' },
    { why: 'no page password', step: 'password', edit: f => { f.mode = 'worker'; }, text: "Still needed: a password for this computer's page." },
    { why: 'no manager', step: 'manager', edit: f => { f.mode = 'worker'; }, text: 'Still needed: a manager and its key.' },
    { why: 'the manager it belongs to', step: 'manager', edit: f => { f.manager.keep_enrollment = true; }, text: '' },
    { why: 'the processor', step: 'cards', edit: () => undefined, text: '' },
    { why: 'nothing to render with', step: 'cards', edit: f => { f.worker.compute = 'gpu'; }, text: 'Turn on a card or the processor.' },
    { why: 'nothing chosen, but environment variables choose', step: 'cards', text: '',
      edit: f => { f.worker.compute = 'gpu'; f.worker.compute_env_override = true; } },
    { why: 'a saved card that is gone', step: 'cards', edit: f => { f.worker.cards = ['gpu9']; }, text: 'Turn off the card that was not found.' },
    { why: 'two brands', step: 'cards', text: 'Leave only cards of one brand on.', edit: f => {
      f.cards = [GPU, setupCard({ address: 'gpu1', brand: 'AMD' })];
      Object.assign(f.worker, { compute: 'gpu', cards: ['gpu0', 'gpu1'] });
    } },
  ];
  for (const c of needs) {
    it(`says what the step ${c.step} needs with ${c.why}`, () => {
      const form = setupForm();
      const confirm = { admin: '', worker: '', same: true };
      c.edit(form, confirm);
      expect(stepNeeds(c.step, form, confirm)).toBe(c.text);
    });
  }

  /** FR-WZ-6, FR-WZ-11: the "again" fields of the passwords this mode asks for must match before sending. */
  const confirms: { why: string; edit: (f: SetupForm, c: PasswordConfirm) => void; message: string }[] = [
    { why: 'admin password differs', message: 'The admin passwords are not the same.',
      edit: (f, c) => { f.admin.password = 'secret-1'; c.admin = 'secret-2'; } },
    { why: 'admin kept: its password is not checked', message: '',
      edit: f => { f.admin.keep_existing = true; f.admin.password = 'x'; } },
    { why: 'page password differs', message: "The passwords for this computer's page are not the same.",
      edit: (f, c) => { f.mode = 'worker'; f.worker.ui_password = 'pw-1'; c.worker = 'pw-2'; } },
    { why: 'the page takes the admin password: its own fields are not checked', message: '',
      edit: (f, c) => { f.worker.ui_password = 'pw-1'; c.same = true; } },
  ];
  for (const c of confirms) {
    it(`checks the password confirmations: ${c.why}`, () => {
      const form = setupForm();
      const confirm = { admin: '', worker: '', same: false };
      c.edit(form, confirm);
      expect(passwordMismatch(form, confirm)).toBe(c.message);
    });
  }
});
