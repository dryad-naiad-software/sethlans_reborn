// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, Input } from '@angular/core';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import { Choice, ChoiceCardsComponent } from '../../../shared/choice-cards.component';
import { addressLabel, cardLabel } from '../../workers/worker-cards.util';
import { brandsOn, cardsOn, forgetCard, missingCards, processorOn, switchCard, switchProcessor, unusedCardsText } from '../card-choice';
import { SetupFieldErrorsComponent } from '../setup-field-errors.component';
import { errorsFor } from '../setup-errors';
import { FieldErrors, SetupCard, SetupForm } from '../setup.types';

const TOGETHER: Choice<boolean>[] = [
  { value: false, title: 'Each its own render', detail: 'The cards work on different pictures at the same time.' },
  { value: true, title: 'All on one picture', detail: 'One Blender render uses all cards together.' },
];

/**
 * What may render: a switch per card and one for the processor. No card is on at first. A card
 * that is on and shows a screen gets a warning; the person decides.
 *
 * A saved card this computer no longer has (removed or swapped) is never dropped quietly: it
 * stays, switched on, until the person turns it off. Counts and warnings use only the cards
 * that are here.
 */
@Component({
  selector: 'app-setup-cards',
  standalone: true,
  imports: [MatSlideToggleModule, ChoiceCardsComponent, SetupFieldErrorsComponent],
  template: `
    @let fixed = form.worker.compute_env_override;
    <app-setup-field-errors [messages]="err('worker')" />
    @if (fixed) {
      <p class="setup-note">
        SETHLANS_COMPUTE_* environment variables set what this computer renders with, so the
        choice below is not saved.
      </p>
    }
    @if (form.cards_os_probe_failed) {
      <p class="setup-warning">The operating system's list of graphics cards could not be read.</p>
    }
    @if (missing().length) {
      <p class="setup-warning">A card chosen earlier was not found on this computer; turn it off to go on.</p>
    }
    @if (!form.cards.length) {
      <p class="setup-note">No graphics cards were found.</p>
    }
    <ul class="setup-switches">
      @for (address of missing(); track address) {
        <li>
          <mat-slide-toggle class="missing-card" labelPosition="before" [checked]="true" (change)="forget(address)">
            <strong>{{ address }}</strong><span>not found on this computer</span>
          </mat-slide-toggle>
        </li>
      }
      @for (card of form.cards; track card.address) {
        <li>
          <mat-slide-toggle class="card" labelPosition="before" [checked]="on().includes(card)" [disabled]="fixed"
                            (change)="setCard(card, $event.checked)">
            <strong>{{ card.name || 'Unnamed card' }}</strong><span>{{ about(card) }}</span>
          </mat-slide-toggle>
        </li>
      }
      <li>
        <mat-slide-toggle class="processor" labelPosition="before" [checked]="processor()" [disabled]="fixed"
                          (change)="setProcessor($event.checked)">
          <strong>Processor (CPU)</strong><span>works for most scenes, but much slower than a graphics card</span>
        </mat-slide-toggle>
      </li>
    </ul>
    <app-setup-field-errors [messages]="err('worker.compute').concat(err('worker.cards'))" />
    @if (unused(); as text) {
      <p class="setup-note unused-cards" role="note">{{ text }}</p>
    }
    @if (screenCard(); as card) {
      <p class="setup-warning">
        {{ label(card) }} shows {{ card.primary_screen ? 'your main screen' : 'a screen' }};
        the desktop can be slow while it renders.
      </p>
    }
    @if (brands().length > 1 && !err('worker.cards').length) {
      <p class="setup-warning">Cards of different brands cannot render together on one computer.</p>
    }
    @if (on().length >= 2 && form.worker.compute !== 'cpu') {
      <h3>More than one card is on. How shall they work?</h3>
      <app-choice-cards class="together" legend="How the cards work" [choices]="ways" [value]="form.worker.combine"
                        [disabled]="fixed" (chosen)="form.worker.combine = $event" />
    }
    <app-setup-field-errors [messages]="err('worker.combine')" />
  `,
})
export class SetupCardsComponent {
  @Input({ required: true }) form!: SetupForm;
  @Input() errors: FieldErrors = {};
  /** Brand and address of each card as well. */
  @Input() details = false;

  readonly ways = TOGETHER;

  err(key: string): string[] {
    return errorsFor(this.errors, key);
  }

  on(): SetupCard[] { return cardsOn(this.form); }
  missing(): string[] { return missingCards(this.form); }
  /** The hint about cards that are found but off; it blocks nothing. */
  unused(): string {
    const text = unusedCardsText(this.form);
    return text && `${text} A graphics card usually renders much faster than the processor.`;
  }

  processor(): boolean { return processorOn(this.form.worker); }
  brands(): string[] { return brandsOn(this.form); }

  setCard(card: SetupCard, on: boolean): void { switchCard(this.form, card.address, on); }
  setProcessor(on: boolean): void { switchProcessor(this.form, on); }
  forget(address: string): void { forgetCard(this.form, address); }

  label(card: SetupCard): string { return cardLabel(card, this.form.cards); }

  /** The second line of a card; its address tells two cards of the same name apart. */
  about(card: SetupCard): string {
    const twins = this.form.cards.filter(other => other.name === card.name).length > 1;
    const screen = card.primary_screen ? 'shows your main screen' : card.screen ? 'shows a screen' : '';
    return [this.details ? card.brand : '', this.details || twins ? addressLabel(card.key) : '', screen]
      .filter(text => text).join(', ');
  }

  /** The first card in use that shows a screen, the main one first. */
  screenCard(): SetupCard | null {
    const on = this.on();
    return on.find(card => card.primary_screen) ?? on.find(card => card.screen) ?? null;
  }
}
