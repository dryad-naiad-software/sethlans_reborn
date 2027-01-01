// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { applyDraft, draftOf, dropDraft, readDraft, writeDraft } from './setup-draft';
import { setupForm } from './setup.fixtures';
import { PasswordConfirm, SetupForm } from './setup.types';

function entered(): { form: SetupForm; confirm: PasswordConfirm } {
  const form = setupForm();
  form.mode = 'worker';
  form.data_folder.path = '/other';
  form.server.port = 9000;
  Object.assign(form.admin, { username: 'ada', password: 'secret-admin' });
  Object.assign(form.worker, { name: 'attic', compute: 'gpu', cards: ['gpu0'], ui_password: 'secret-page' });
  Object.assign(form.database, { engine: 'mysql', host: 'db', password: 'secret-db' });
  Object.assign(form.manager, { url: 'https://m:8080', name: 'Farm', enrollment_key: 'secret-key' });
  form.launcher.start_at_login = false;
  return { form, confirm: { admin: 'secret-admin', worker: 'secret-page', same: false } };
}

describe('setup-draft (#882)', () => {
  beforeEach(() => dropDraft());
  afterEach(() => dropDraft());

  it('brings everything back after a reload but passwords and the key, which are never stored', () => {
    const { form, confirm } = entered();
    writeDraft(form, confirm, true, 'boot-1');
    expect(JSON.stringify({ ...sessionStorage })).not.toContain('secret');

    const fresh = setupForm();
    const again = { admin: '', worker: '', same: true };
    applyDraft(fresh, again, readDraft('boot-1')!);
    expect(readDraft('boot-1')!.values.more).toBeTrue();
    form.admin.password = form.worker.ui_password = form.database.password = form.manager.enrollment_key = '';
    expect(fresh).toEqual(form);
    expect(again).toEqual({ admin: '', worker: '', same: false });
  });

  it('has the passwords too while the page stays open', () => {
    const { form, confirm } = entered();
    const fresh = setupForm();
    const again = { admin: '', worker: '', same: true };
    applyDraft(fresh, again, draftOf(form, confirm, true, 'boot-1'));
    expect(fresh).toEqual(form);
    expect(again).toEqual(confirm);
  });

  it('belongs to one start of the setup program', () => {
    const { form, confirm } = entered();
    writeDraft(form, confirm, true, 'boot-1');
    expect(readDraft('boot-2')).toBeNull();
    sessionStorage.setItem('sethlans.setup', '{broken');
    expect(readDraft('boot-1')).toBeNull();
  });

  it('leaves to the server what this computer fixes or does not have', () => {
    const { form, confirm } = entered();
    form.admin.keep_existing = form.manager.keep_enrollment = true;
    form.worker.unreal_enabled = true;
    writeDraft(form, confirm, true, 'boot-1');
    const fresh = setupForm();
    fresh.modes = ['manager'];
    fresh.mode = 'manager';
    fresh.worker.compute_env_override = fresh.worker.unreal_enabled_env = true;
    applyDraft(fresh, { ...confirm }, readDraft('boot-1')!);
    expect(fresh.mode).toBe('manager');
    expect(fresh.admin.keep_existing).toBeFalse();
    expect(fresh.manager.keep_enrollment).toBeFalse();
    expect(fresh.worker).toEqual(jasmine.objectContaining({ compute: 'cpu', cards: [], unreal_enabled: false }));
  });
});
