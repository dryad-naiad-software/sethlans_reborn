// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { SetupCard, SetupForm, SetupWorker } from './setup.types';

/**
 * The switches of the cards and the processor, on top of what the server knows: `compute`
 * and the ticked `cards`. `compute` is about Blender only: with `cpu` the ticked cards still
 * render Unreal Engine work. So no card is on only while `compute` is `cpu` without Unreal.
 */

/**
 * Workers whose cards Blender shall leave to Unreal. Remembered beside `compute`, which cannot
 * say it while the processor or every card is off.
 */
const blenderKeptOff = new WeakSet<SetupWorker>();

export function processorOn(worker: SetupWorker): boolean {
  return worker.compute !== 'gpu';
}

/** The cards of this computer that will render, for Blender or for Unreal. */
export function cardsOn(form: SetupForm): SetupCard[] {
  const { compute, cards, unreal_enabled } = form.worker;
  return compute === 'cpu' && !unreal_enabled ? [] : form.cards.filter(card => cards.includes(card.address));
}

/** The cards that are on work for Unreal only; Blender takes the processor. */
export function onlyUnrealUsesCards(form: SetupForm): boolean {
  return form.worker.compute === 'cpu' && cardsOn(form).length > 0;
}

/** Unreal work is wanted, but no card is on. Environment variables may choose cards that are not known here. */
export function unrealWithoutCard(form: SetupForm): boolean {
  return form.worker.unreal_enabled && !form.worker.compute_env_override && !cardsOn(form).length;
}

/**
 * Cards that could render but are off, while no card was ever chosen: worth a word, since
 * none is switched on by itself. A card of an unknown brand is not counted.
 */
export function unusedCards(form: SetupForm): SetupCard[] {
  const { cards, compute_env_override } = form.worker;
  return cards.length || compute_env_override ? [] : form.cards.filter(card => card.brand !== null);
}

/** "GeForce RTX 5090 was found but is off." or "2 graphics cards were found but are off.", '' for none. */
export function unusedCardsText(form: SetupForm, single?: string): string {
  const unused = unusedCards(form);
  if (!unused.length) return '';
  return unused.length === 1 ? `${single ?? (unused[0].name || 'A graphics card')} was found but is off.`
    : `${unused.length} graphics cards were found but are off.`;
}

/** Chosen addresses that are not among this computer's cards, in saved order: never dropped quietly. */
export function missingCards(form: SetupForm): string[] {
  const here = new Set(form.cards.map(card => card.address));
  return form.worker.cards.filter(address => !here.has(address));
}

function rememberBlender(form: SetupForm): void {
  if (onlyUnrealUsesCards(form)) blenderKeptOff.add(form.worker);
}

function choose(form: SetupForm, addresses: string[], processor: boolean): void {
  const worker = form.worker;
  const both = blenderKeptOff.has(worker) ? 'cpu' : 'cpu_gpu';
  worker.cards = [...missingCards(form), ...addresses];
  worker.compute = addresses.length ? (processor ? both : 'gpu') : (processor ? 'cpu' : 'gpu');
  if (addresses.length < 2) worker.combine = false;
}

export function switchCard(form: SetupForm, address: string, on: boolean): void {
  rememberBlender(form);
  const now = new Set(cardsOn(form).map(card => card.address));
  if (on) now.add(address);
  else now.delete(address);
  choose(form, form.cards.map(card => card.address).filter(entry => now.has(entry)), processorOn(form.worker));
}

export function switchProcessor(form: SetupForm, on: boolean): void {
  rememberBlender(form);
  choose(form, cardsOn(form).map(card => card.address), on);
}

/** Whether Blender uses the cards beside Unreal. Without them it needs the processor, which must be on. */
export function switchBlenderOnCards(form: SetupForm, on: boolean): void {
  if (on) blenderKeptOff.delete(form.worker);
  else blenderKeptOff.add(form.worker);
  choose(form, cardsOn(form).map(card => card.address), true);
}

/** While Blender uses the processor only, cards go off with Unreal, and none that was shown off comes on with it. */
export function switchUnreal(form: SetupForm, on: boolean): void {
  if (form.worker.compute === 'cpu' && !form.worker.compute_env_override) {
    form.worker.cards = missingCards(form);
    form.worker.combine = false;
  }
  if (!on) blenderKeptOff.delete(form.worker);
  form.worker.unreal_enabled = on;
}

export function forgetCard(form: SetupForm, address: string): void {
  form.worker.cards = form.worker.cards.filter(entry => entry !== address);
}

/** The brands of the cards that are on; the server takes one brand only. */
export function brandsOn(form: SetupForm): string[] {
  return [...new Set(cardsOn(form).map(card => card.brand).filter(brand => brand !== null))];
}
