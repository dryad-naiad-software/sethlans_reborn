// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { SetupCard, SetupForm, SetupWorker } from './setup.types';

/**
 * The switches of the cards and the processor, on top of what the server knows: `compute`
 * and the ticked `cards`. No card is on while `compute` is `cpu`, whatever is ticked.
 */

export function processorOn(worker: SetupWorker): boolean {
  return worker.compute !== 'gpu';
}

/** The cards of this computer that will render. */
export function cardsOn(form: SetupForm): SetupCard[] {
  return form.worker.compute === 'cpu' ? [] : form.cards.filter(card => form.worker.cards.includes(card.address));
}

/** Chosen addresses that are not among this computer's cards, in saved order: never dropped quietly. */
export function missingCards(form: SetupForm): string[] {
  const here = new Set(form.cards.map(card => card.address));
  return form.worker.cards.filter(address => !here.has(address));
}

function choose(form: SetupForm, addresses: string[], processor: boolean): void {
  const worker = form.worker;
  worker.cards = [...missingCards(form), ...addresses];
  worker.compute = addresses.length ? (processor ? 'cpu_gpu' : 'gpu') : (processor ? 'cpu' : 'gpu');
  if (addresses.length < 2) worker.combine = false;
}

export function switchCard(form: SetupForm, address: string, on: boolean): void {
  const now = new Set(cardsOn(form).map(card => card.address));
  if (on) now.add(address);
  else now.delete(address);
  choose(form, form.cards.map(card => card.address).filter(entry => now.has(entry)), processorOn(form.worker));
}

export function switchProcessor(form: SetupForm, on: boolean): void {
  choose(form, cardsOn(form).map(card => card.address), on);
}

export function forgetCard(form: SetupForm, address: string): void {
  form.worker.cards = form.worker.cards.filter(entry => entry !== address);
}

/** The brands of the cards that are on; the server takes one brand only. */
export function brandsOn(form: SetupForm): string[] {
  return [...new Set(cardsOn(form).map(card => card.brand).filter(brand => brand !== null))];
}
