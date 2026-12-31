// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, Input, OnInit } from '@angular/core';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import {
  cardsOn, onlyUnrealUsesCards, processorOn, switchBlenderOnCards, switchUnreal, unrealWithoutCard,
} from '../card-choice';
import { SetupFieldErrorsComponent } from '../setup-field-errors.component';
import { errorsFor } from '../setup-errors';
import { FieldErrors, SetupForm } from '../setup.types';

/** Whether this computer takes Unreal Engine work, and whether Blender shares the cards with it. */
@Component({
  selector: 'app-setup-unreal-section',
  standalone: true,
  imports: [MatSlideToggleModule, SetupFieldErrorsComponent],
  template: `
    @let worker = form.worker;
    <ul class="setup-switches">
      <li>
        <mat-slide-toggle class="unreal" labelPosition="before" [checked]="worker.unreal_enabled"
                          [disabled]="worker.unreal_enabled_env" (change)="setUnreal($event.checked)">
          <strong>Unreal Engine work</strong>
          <span>only when Unreal Engine is installed on this computer</span>
        </mat-slide-toggle>
      </li>
      @if (offersBlender()) {
        <li>
          <mat-slide-toggle class="blender-cards" labelPosition="before" [checked]="blenderOnCards()"
                            [disabled]="worker.compute_env_override || !processor()" (change)="setBlender($event.checked)">
            <strong>Blender may use the cards too</strong>
            <span>{{ processor() ? 'when off, Blender uses only the processor' : 'it has to while the processor is off' }}</span>
          </mat-slide-toggle>
        </li>
      }
    </ul>
    <div role="status">
      @if (withoutCard()) {
        <p class="setup-note unreal-needs-card">Unreal Engine work needs a graphics card{{
          form.cards.length ? '. Switch one on above.' : ', and none was found.' }}</p>
      }
    </div>
    @if (worker.unreal_enabled_env) {
      <p class="setup-note">An environment variable sets this; it is not changed here.</p>
    }
    <app-setup-field-errors [messages]="messages()" />
  `,
})
export class SetupUnrealSectionComponent implements OnInit {
  @Input({ required: true }) form!: SetupForm;
  @Input() errors: FieldErrors = {};
  /** Always offer the choice about Blender, not only when it is not the usual one. */
  @Input() details = false;

  /** The choice about Blender was not the usual one when this was opened: it stays in sight then. */
  private unusual = false;

  ngOnInit(): void {
    this.unusual = onlyUnrealUsesCards(this.form);
  }

  messages(): string[] {
    return errorsFor(this.errors, 'worker.unreal_enabled');
  }

  processor(): boolean { return processorOn(this.form.worker); }
  blenderOnCards(): boolean { return !onlyUnrealUsesCards(this.form); }
  withoutCard(): boolean { return unrealWithoutCard(this.form); }

  offersBlender(): boolean {
    return this.form.worker.unreal_enabled && cardsOn(this.form).length > 0
      && (this.details || this.unusual || onlyUnrealUsesCards(this.form));
  }

  setUnreal(on: boolean): void { switchUnreal(this.form, on); }
  setBlender(on: boolean): void { switchBlenderOnCards(this.form, on); }
}
