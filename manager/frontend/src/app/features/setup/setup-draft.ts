// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { PasswordConfirm, SetupForm } from './setup.types';

/**
 * What was entered, for the time the page has to read the form again. In this tab's storage it
 * survives a reload, without the passwords and the manager's key. In memory, for a session that
 * ended while the page stayed open, it has them too. It belongs to one start of the setup program.
 */

const KEY = 'sethlans.setup';

interface Secrets {
  admin: string;
  worker: string;
  database: string;
  key: string;
  again: { admin: string; worker: string };
}

export interface SetupDraft {
  bootId: string;
  values: ReturnType<typeof valuesOf>;
  secrets?: Secrets;
}

function valuesOf(form: SetupForm, confirm: PasswordConfirm, more: boolean) {
  const { password: _db, password_set: _set, ...database } = form.database;
  const { username, email, keep_existing, replace_password } = form.admin;
  const { name, compute, cards, combine, unreal_enabled } = form.worker;
  const { url, name: managerName, keep_enrollment } = form.manager;
  return {
    mode: form.mode, path: form.data_folder.path, server: { ...form.server }, database,
    admin: { username, email, keep_existing, replace_password },
    worker: { name, compute, cards: [...cards], combine, unreal_enabled },
    manager: { url, name: managerName, keep_enrollment },
    launcher: { ...form.launcher }, same: confirm.same, more,
  };
}

/** For the page's own memory: with the passwords. `more`: "More settings" is open. */
export function draftOf(form: SetupForm, confirm: PasswordConfirm, more: boolean, bootId: string): SetupDraft {
  return {
    bootId, values: valuesOf(form, confirm, more),
    secrets: {
      admin: form.admin.password, worker: form.worker.ui_password, database: form.database.password,
      key: form.manager.enrollment_key, again: { admin: confirm.admin, worker: confirm.worker },
    },
  };
}

export function writeDraft(form: SetupForm, confirm: PasswordConfirm, more: boolean, bootId: string): void {
  try {
    sessionStorage.setItem(KEY, JSON.stringify({ bootId, values: valuesOf(form, confirm, more) }));
  } catch { /* no storage: a reload starts again */ }
}

/** The kept entries, when they belong to this start of the setup program. */
export function readDraft(bootId: string): SetupDraft | null {
  try {
    const draft = JSON.parse(sessionStorage.getItem(KEY) ?? 'null') as SetupDraft | null;
    return draft?.values && draft.bootId === bootId ? draft : null;
  } catch {
    return null;
  }
}

export function dropDraft(): void {
  try {
    sessionStorage.removeItem(KEY);
  } catch { /* nothing was kept */ }
}

/** Puts the entries into a form that was just read; what this computer fixes or lacks stays the server's. */
export function applyDraft(form: SetupForm, confirm: PasswordConfirm, draft: SetupDraft): void {
  const { values, secrets } = draft;
  if (form.modes.includes(values.mode)) form.mode = values.mode;
  form.data_folder.path = values.path;
  Object.assign(form.server, values.server);
  Object.assign(form.database, values.database);
  Object.assign(form.admin, values.admin, { keep_existing: values.admin.keep_existing && form.admin.accounts_exist });
  const { compute, cards, combine, unreal_enabled, name } = values.worker;
  form.worker.name = name;
  if (!form.worker.compute_env_override) Object.assign(form.worker, { compute, cards, combine });
  if (!form.worker.unreal_enabled_env) form.worker.unreal_enabled = unreal_enabled;
  Object.assign(form.manager, values.manager, { keep_enrollment: values.manager.keep_enrollment && !!form.enrollment });
  Object.assign(form.launcher, values.launcher);
  confirm.same = values.same;
  if (!secrets) return;
  form.admin.password = secrets.admin;
  form.worker.ui_password = secrets.worker;
  form.database.password = secrets.database;
  form.manager.enrollment_key = secrets.key;
  Object.assign(confirm, secrets.again);
}
