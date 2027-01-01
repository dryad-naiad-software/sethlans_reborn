// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, ElementRef, EventEmitter, Input, OnChanges, Output, SimpleChanges, ViewChild } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { StepListComponent } from '../../shared/step-list.component';
import { STEP_ICONS, STEP_TITLES, SetupStepId, stepNeeds, stepsFor } from './setup-steps';
import { SetupSummaryComponent } from './setup-summary.component';
import { FieldCodes, FieldErrors, PasswordConfirm, SetupForm, SetupProposed } from './setup.types';
import { SetupAdminSectionComponent } from './sections/setup-admin-section.component';
import { SetupCardsComponent } from './sections/setup-cards.component';
import { SetupManagerSectionComponent } from './sections/setup-manager-section.component';
import { SetupModeSectionComponent } from './sections/setup-mode-section.component';
import { SetupMoreSettingsComponent } from './sections/setup-more-settings.component';
import { SetupPagePasswordComponent } from './sections/setup-page-password.component';
import { SetupUnrealSectionComponent } from './sections/setup-unreal-section.component';

const HEADINGS: Record<SetupStepId, string> = {
  computer: 'What shall this computer do?', manager: 'Which manager does it work for?',
  cards: 'What may Sethlans render with?', account: 'Your account', password: "A password for this computer's page",
  check: 'Is everything right?',
};

/** One question at a time; what most people leave as it is, is folded away in the last step. */
@Component({
  selector: 'app-setup-steps-view',
  standalone: true,
  imports: [MatButtonModule, StepListComponent, SetupSummaryComponent, SetupAdminSectionComponent, SetupCardsComponent,
    SetupManagerSectionComponent, SetupModeSectionComponent, SetupMoreSettingsComponent, SetupPagePasswordComponent,
    SetupUnrealSectionComponent],
  templateUrl: './setup-steps-view.component.html',
})
export class SetupStepsViewComponent implements OnChanges {
  @Input({ required: true }) form!: SetupForm;
  @Input() errors: FieldErrors = {};
  @Input() codes: FieldCodes = {};
  @Input({ required: true }) confirm!: PasswordConfirm;
  @Input({ required: true }) proposed!: SetupProposed;
  /** The step the address names. */
  @Input({ required: true }) step!: SetupStepId;
  @Input() submitting = false;
  /** "More settings" in the last step is open. */
  @Input() more = false;
  @Output() moreChange = new EventEmitter<boolean>();
  @Output() placeChange = new EventEmitter<SetupStepId>();
  /** The wanted step cannot be shown yet: the address should name this one instead. */
  @Output() placeCorrected = new EventEmitter<SetupStepId>();
  @Output() finish = new EventEmitter<void>();

  @ViewChild('heading', { static: true }) private readonly heading!: ElementRef<HTMLElement>;
  /** The steps that were shown; only they count as done. */
  private readonly seen = new Set<SetupStepId>();
  readonly titles = STEP_TITLES;
  readonly icons = STEP_ICONS;
  readonly headings = HEADINGS;
  /** "Next" was pressed on a step that needs something: from then on it says what. */
  tried = false;

  ngOnChanges(changes: SimpleChanges): void {
    if (!changes['step']) return;
    this.tried = false;
    const steps = this.steps;
    if (!this.seen.size) steps.slice(0, steps.indexOf(this.current)).forEach(step => this.seen.add(step));
    const current = this.current;
    this.seen.add(current);
    // Else the wanted step would appear in the middle of typing what is missing here.
    if (current !== this.step) void Promise.resolve().then(() => this.placeCorrected.emit(current));
  }

  get steps(): SetupStepId[] { return stepsFor(this.form.mode); }

  /** The step that is shown: the wanted one, but none past the first that still needs something. */
  get current(): SetupStepId {
    const steps = this.steps;
    return steps[Math.min(Math.max(steps.indexOf(this.step), 0), this.passable(steps))];
  }

  /** The furthest step that may be chosen in the list. */
  get reached(): number {
    const steps = this.steps;
    const unseen = steps.findIndex(step => !this.seen.has(step));
    return Math.min(unseen < 0 ? steps.length - 1 : unseen - 1, this.passable(steps));
  }

  get needs(): string { return this.tried ? stepNeeds(this.current, this.form, this.confirm) : ''; }

  get nextText(): string { return `Next: ${STEP_TITLES[this.steps[this.steps.indexOf(this.current) + 1]].toLowerCase()}`; }

  back(): void { this.placeChange.emit(this.steps[this.steps.indexOf(this.current) - 1]); }

  next(): void {
    const current = this.current;
    if (current === 'check') {
      this.finish.emit();
      return;
    }
    this.tried = true;
    if (!stepNeeds(current, this.form, this.confirm)) this.placeChange.emit(this.steps[this.steps.indexOf(current) + 1]);
  }

  focusHeading(): void { this.heading.nativeElement.focus(); }

  private passable(steps: SetupStepId[]): number {
    const stop = steps.findIndex(step => stepNeeds(step, this.form, this.confirm) !== '');
    return stop < 0 ? steps.length - 1 : stop;
  }
}
