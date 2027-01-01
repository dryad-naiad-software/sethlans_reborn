// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { brandsOn, cardsOn, missingCards, processorOn } from './card-choice';
import { SECTION_KEYS } from './setup-errors';
import { FieldErrors, PasswordConfirm, SetupForm, SetupMode } from './setup.types';

export type SetupStepId = 'computer' | 'manager' | 'cards' | 'account' | 'password' | 'check';

export const STEP_TITLES: Record<SetupStepId, string> = {
  computer: 'This computer', manager: 'Which manager', cards: 'Graphics cards', account: 'Your account',
  password: 'Page password', check: 'Check and finish',
};

export const STEP_ICONS: Record<SetupStepId, string> = {
  computer: 'computer', manager: 'dns', cards: 'tune', account: 'person', password: 'lock', check: 'flag',
};

const STEPS: Record<SetupMode, SetupStepId[]> = {
  manager: ['computer', 'account', 'check'],
  manager_worker: ['computer', 'cards', 'account', 'check'],
  worker: ['computer', 'manager', 'cards', 'password', 'check'],
};

export function stepsFor(mode: SetupMode): SetupStepId[] {
  return STEPS[mode];
}

export function isStep(value: string | null): value is SetupStepId {
  return value !== null && value in STEP_TITLES;
}

/** The server's keys whose field a step shows; the last one has more of them in some modes. */
const STEP_KEYS: Record<SetupStepId, readonly string[]> = {
  computer: SECTION_KEYS['mode'],
  manager: SECTION_KEYS['manager'],
  cards: ['worker', 'worker.compute', 'worker.cards', 'worker.combine', 'worker.unreal_enabled'],
  account: [...SECTION_KEYS['admin'], 'worker.ui_password'],
  password: ['worker.ui_password'],
  check: SECTION_KEYS['data_folder'],
};

function keysOf(step: SetupStepId, mode: SetupMode): readonly string[] {
  if (step !== 'check') return STEP_KEYS[step];
  return [...STEP_KEYS.check, ...(mode === 'manager' ? [] : ['worker.name']),
    ...(mode === 'worker' ? [] : [...SECTION_KEYS['server'], ...SECTION_KEYS['database']])];
}

/** A field that the step shows in this mode was refused. */
export function stepRefused(errors: FieldErrors, step: SetupStepId, mode: SetupMode): boolean {
  return keysOf(step, mode).some(key => (errors[key]?.length ?? 0) > 0);
}

/** The step of the first refused field; `null`: no field of this mode was refused. */
export function placeOfErrors(errors: FieldErrors, mode: SetupMode): SetupStepId | null {
  return stepsFor(mode).find(step => stepRefused(errors, step, mode)) ?? null;
}

/** This computer's page takes the password of the admin account that is entered beside it. */
export function sharesPassword(form: SetupForm, confirm: PasswordConfirm): boolean {
  return confirm.same && maySharePassword(form);
}

export function maySharePassword(form: SetupForm): boolean {
  return form.mode === 'manager_worker' && !form.admin.keep_existing;
}

/** Passwords that were entered twice and differ, as a sentence; '' when all is well. */
export function passwordMismatch(form: SetupForm, confirm: PasswordConfirm): string {
  if (form.mode !== 'worker' && !form.admin.keep_existing && confirm.admin !== form.admin.password) {
    return 'The admin passwords are not the same.';
  }
  if (form.mode !== 'manager' && !sharesPassword(form, confirm) && confirm.worker !== form.worker.ui_password) {
    return "The passwords for this computer's page are not the same.";
  }
  return '';
}

function listText(parts: string[]): string {
  return parts.length < 2 ? parts.join('') : `${parts.slice(0, -1).join(', ')} and ${parts[parts.length - 1]}`;
}

function cardNeeds(form: SetupForm): string {
  if (form.worker.compute_env_override) return '';
  if (missingCards(form).length) return 'Turn off the card that was not found.';
  if (!cardsOn(form).length && !processorOn(form.worker)) return 'Turn on a card or the processor.';
  return brandsOn(form).length > 1 ? 'Leave only cards of one brand on.' : '';
}

/** What a step still needs before the next one, '' for nothing. The server checks everything again. */
export function stepNeeds(step: SetupStepId, form: SetupForm, confirm: PasswordConfirm): string {
  const missing: string[] = [];
  if (step === 'cards') return cardNeeds(form);
  if (step === 'manager' && !form.manager.keep_enrollment) {
    if (!form.manager.url.trim()) missing.push('a manager');
    if (!form.manager.enrollment_key.trim()) missing.push('its key');
  }
  if (step === 'account' && !form.admin.keep_existing) {
    if (!form.admin.username.trim()) missing.push('a username');
    if (!form.admin.password) missing.push('a password');
  }
  if ((step === 'account' || step === 'password') && form.mode !== 'manager'
      && !sharesPassword(form, confirm) && !form.worker.ui_password && !form.worker.ui_password_set) {
    missing.push("a password for this computer's page");
  }
  if (missing.length) return `Still needed: ${listText(missing)}.`;
  return step === 'account' || step === 'password' ? passwordMismatch(form, confirm) : '';
}
