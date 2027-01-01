// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { cardsOn, onlyUnrealUsesCards, processorOn, unrealWithoutCard, unusedCardsText } from './card-choice';
import { cardLabel } from '../workers/worker-cards.util';
import { SetupStepId, sharesPassword, stepsFor } from './setup-steps';
import { PasswordConfirm, SetupForm, SetupMode, SetupProposed } from './setup.types';

/** What the last step says about the choices, in words. */

export const MODES: Record<SetupMode, { title: string; detail: string }> = {
  manager_worker: { title: 'Manage and render', detail: 'This computer hands out the work and renders too.' },
  manager: { title: 'Only manage', detail: 'It hands out the work; other computers render.' },
  worker: { title: 'Only render', detail: 'It renders for a manager on another computer.' },
};

const ENGINES = { sqlite: 'a file on this computer', postgresql: 'PostgreSQL', mysql: 'MySQL or MariaDB' };

/** The manager this computer belongs to already: its saved name, else that of a found one, else its address. */
export function enrolledName(form: SetupForm): string {
  const enrollment = form.enrollment;
  if (!enrollment) return '';
  const found = enrollment.manager_id
    ? form.managers.find(entry => entry.manager_id === enrollment.manager_id) : undefined;
  const name = enrollment.manager_name || found?.name || '';
  const host = enrollment.host ?? '';
  const where = host && enrollment.port ? `${host}:${enrollment.port}` : host;
  if (name) return where ? `${name} (${where})` : name;
  return where || enrollment.manager_id || 'the current manager';
}

function cardsText(form: SetupForm): string {
  const worker = form.worker;
  const unreal = unrealWithoutCard(form) ? ' Unreal Engine work cannot run: no graphics card is on.'
    : worker.unreal_enabled ? ' Renders Unreal Engine work too.' : '';
  if (worker.compute_env_override) return `Set by environment variables of this computer.${unreal}`;
  const cards = cardsOn(form).map(card => cardLabel(card, form.cards));
  if (onlyUnrealUsesCards(form)) return `Blender: only the processor. Unreal Engine: ${cards.join(', ')}.`;
  const together = cards.length > 1 ? (worker.combine ? ', all on one picture' : ', each its own render') : '';
  const processor = processorOn(worker) ? (cards.length ? ', and the processor' : 'Only the processor') : '';
  const unused = unusedCardsText(form, 'A graphics card');
  return `${cards.join(', ')}${together}${processor}.${unused ? ` ${unused}` : ''}${unreal}`;
}

function pagePasswordText(form: SetupForm, confirm: PasswordConfirm): string {
  if (sharesPassword(form, confirm)) return "This computer's page has the same password.";
  return form.worker.ui_password ? "This computer's page has its own password." : "This computer's page keeps its password.";
}

function stepText(step: SetupStepId, form: SetupForm, confirm: PasswordConfirm): string {
  switch (step) {
    case 'computer':
      return `${MODES[form.mode].title}. ${form.launcher.start_at_login
        ? 'Sethlans starts when you log in.' : 'Sethlans does not start by itself.'}`;
    case 'manager':
      return form.manager.keep_enrollment ? `Stays with ${enrolledName(form)}`
        : [form.manager.name, form.manager.url.trim()].filter(text => text).join(', ');
    case 'cards': return cardsText(form);
    case 'password': return pagePasswordText(form, confirm);
    case 'account': {
      const admin = form.admin.keep_existing ? 'The admin accounts stay as they are.'
        : `${form.admin.username.trim()}${form.admin.replace_password ? ', with a new password' : ''}.`;
      return form.mode === 'manager_worker' ? `${admin} ${pagePasswordText(form, confirm)}` : admin;
    }
    case 'check': return '';
  }
}

export interface SummaryLine {
  step: SetupStepId;
  text: string;
}

export function summaryLines(form: SetupForm, confirm: PasswordConfirm): SummaryLine[] {
  return stepsFor(form.mode).filter(step => step !== 'check')
    .map(step => ({ step, text: stepText(step, form, confirm) }));
}

function databaseText(form: SetupForm): string {
  const db = form.database;
  if (db.engine === 'sqlite') return db.name.trim() ? `Database: the file ${db.name.trim()}` : '';
  const port = db.port ? `:${db.port}` : '';
  return `Database: ${ENGINES[db.engine]}, "${db.name}" on ${db.host}${port}, ${db.tls ? 'encrypted' : 'not encrypted'}`;
}

/** Everything under "More settings" that is not as usual, in the order of its fields. */
export function unusualSettings(form: SetupForm, proposed: SetupProposed): string[] {
  const lines: string[] = [];
  if (form.data_folder.path !== proposed.dataPath) lines.push(`Files go to ${form.data_folder.path || 'none'}`);
  if (form.mode !== 'manager' && form.worker.name !== proposed.workerName) {
    lines.push(`Name of this computer in Sethlans: ${form.worker.name || 'none'}`);
  }
  if (form.mode !== 'worker') {
    if (form.server.host !== '0.0.0.0') {
      lines.push(form.server.host === '127.0.0.1' ? 'Network: only this computer can reach the manager'
        : `Network: the manager answers on ${form.server.host} only`);
    }
    if (form.server.port !== 8080) lines.push(`Port: ${form.server.port ?? 'none'}`);
    const database = databaseText(form);
    if (database) lines.push(database);
  }
  return lines;
}
