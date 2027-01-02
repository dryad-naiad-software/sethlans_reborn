// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { refusalText } from '../../core/services/refusal-text.util';

/** What a person does with their phone code. */
export type PhoneCodeTask = 'setUp' | 'newPhone' | 'newPaperCodes' | 'turnOff';

/** The first step of each task, which asks for the password. */
export const PROOF_TEXT: Record<PhoneCodeTask, { title: string; text: string; button: string }> = {
  setUp: { title: 'Set up the phone code', text: 'First enter your password.', button: 'Continue' },
  newPhone: { title: 'Set up a new phone', text: 'First enter your password and a code.', button: 'Continue' },
  newPaperCodes: { title: 'New paper codes', text: 'Your old paper codes stop working.', button: 'Make new codes' },
  turnOff: { title: 'Turn off the phone code', text: 'You then sign in with your password alone.', button: 'Turn off' },
};

/** From here on a person is told to make new ones. */
const FEW_PAPER_CODES = 3;

export function paperCodesLeft(left: number): { few: boolean; text: string } {
  if (left > FEW_PAPER_CODES) return { few: false, text: `${left} paper codes left.` };
  if (left === 0) return { few: true, text: 'No paper codes left. Make new ones.' };
  return { few: true, text: `Only ${left} paper ${left === 1 ? 'code' : 'codes'} left. Make new ones.` };
}

/** Why a step was refused, and the field it is about. A new object for each refusal. */
export interface StepRefusal {
  text: string;
  field: 'password' | 'code' | null;
}

const CODE_REFUSALS = ['wrong_code', 'code_format', 'code_required', 'clock_differs'];

export function refusalCode(err: unknown): string {
  const code = (err as { error?: { code?: unknown } | null } | null)?.error?.code;
  return typeof code === 'string' ? code : '';
}

export function stepRefusal(err: unknown): StepRefusal {
  const code = refusalCode(err);
  const field = code === 'wrong_password' ? 'password' : CODE_REFUSALS.includes(code) ? 'code' : null;
  return { text: refusalText(err, 'That could not be done. Try again.'), field };
}
