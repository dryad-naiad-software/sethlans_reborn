// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { NgTemplateOutlet } from '@angular/common';
import {
  Component, ElementRef, EventEmitter, Injector, Input, OnChanges, Output, SimpleChanges, ViewChild,
  afterNextRender, inject,
} from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { focusFirstRefused } from './focus-field.util';
import { SetupAdvancedViewComponent } from './setup-advanced-view.component';
import { SetupApiService } from './setup-api.service';
import { otherErrors, sectionHasErrors, sectionsFor } from './setup-errors';
import { SetupGuidedViewComponent } from './setup-guided-view.component';
import { SetupIntroComponent } from './setup-intro.component';
import { SetupPlace, SetupStepId, passwordMismatch, placeOfErrors, sharesPassword } from './setup-steps';
import {
  FieldCodes, FieldErrors, FinishInfo, PasswordConfirm, SetupFailure, SetupForm, SetupProposed,
} from './setup.types';

/** The one form, in steps or all on one page, sent once: both ways change and send the same entries. */
@Component({
  selector: 'app-setup-form',
  standalone: true,
  imports: [NgTemplateOutlet, MatButtonModule, MatProgressSpinnerModule,
    SetupAdvancedViewComponent, SetupGuidedViewComponent, SetupIntroComponent],
  templateUrl: './setup-form.component.html',
  styles: [`
    /* Beside the page's heading, which the page draws above this. */
    .mode-row { display: flex; justify-content: flex-end; margin: -58px 0 24px; }
    .saving { display: flex; align-items: center; gap: 8px; min-height: 24px; margin-top: 12px; }
  `],
})
export class SetupFormComponent implements OnChanges {
  private readonly api = inject(SetupApiService);
  private readonly injector = inject(Injector);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;

  @Input({ required: true }) form!: SetupForm;
  @Input({ required: true }) confirm!: PasswordConfirm;
  @Input({ required: true }) proposed!: SetupProposed;
  /** The step the address names, or everything on one page. */
  @Input({ required: true }) place!: SetupPlace;
  /** Something to say above the place that is shown first. */
  @Input() note = '';
  @Output() placeChange = new EventEmitter<SetupPlace>();
  /** Another step has to be shown than the address names. */
  @Output() placeCorrected = new EventEmitter<SetupPlace>();
  @Output() finished = new EventEmitter<FinishInfo>();
  /** The session expired or was replaced: the page asks for the token again. */
  @Output() sessionLost = new EventEmitter<string>();

  errors: FieldErrors = {};
  codes: FieldCodes = {};
  message = '';
  submitting = false;
  /** The advanced mode was opened for a refused field that no step has. */
  forced = false;
  /** The step to come back to from the advanced mode. */
  step: SetupStepId = 'computer';
  firstPlace?: SetupPlace;
  readonly seen = new Set<SetupStepId>();
  /** Where the focus goes once the next place is shown. */
  private focusNext: 'heading' | 'field' | 'stay' = 'heading';

  /** The one alert line after a failed submit: the message, or the "need a change" line. */
  @ViewChild('summary') private summary?: ElementRef<HTMLElement>;
  @ViewChild(SetupGuidedViewComponent) private guided?: SetupGuidedViewComponent;

  get advanced(): boolean { return this.place === 'advanced'; }

  ngOnChanges(changes: SimpleChanges): void {
    if (!changes['place']) return;
    this.firstPlace ??= this.place;
    if (this.place !== 'advanced') {
      this.step = this.place;
      this.forced = false;
    }
    const focus = this.focusNext;
    this.focusNext = 'heading';
    if (focus === 'stay') return;
    afterNextRender(() => {
      if (focus === 'field' && focusFirstRefused(this.host)) return;
      if (this.guided) this.guided.focusHeading();
      else this.host.querySelector<HTMLElement>('.mode-switch')?.focus();
    }, { injector: this.injector });
  }

  /** The button stays where it is and keeps the focus. */
  switchMode(): void {
    this.focusNext = 'stay';
    this.placeChange.emit(this.advanced ? this.step : 'advanced');
  }

  correct(step: SetupStepId): void {
    if (this.firstPlace === this.place) this.firstPlace = step;
    this.placeCorrected.emit(step);
  }

  others(): string[] {
    return otherErrors(this.errors);
  }

  /** A refused field is among the ones shown now. */
  refusedHere(): boolean {
    if (this.advanced) return sectionsFor(this.form.mode).some(section => sectionHasErrors(this.errors, section));
    return placeOfErrors(this.errors, this.form.mode) === this.place;
  }

  submit(): void {
    if (this.submitting) return;
    this.errors = {};
    this.codes = {};
    this.message = passwordMismatch(this.form, this.confirm);
    if (this.message) {
      this.focusSummary();
      return;
    }
    this.submitting = true;
    this.api.submit(this.answers()).subscribe({
      next: info => {
        this.submitting = false;
        this.finished.emit(info);
      },
      error: (failure: SetupFailure) => this.failed(failure),
    });
  }

  private answers(): SetupForm {
    if (!sharesPassword(this.form, this.confirm)) return this.form;
    return { ...this.form, worker: { ...this.form.worker, ui_password: this.form.admin.password } };
  }

  private failed(failure: SetupFailure): void {
    this.submitting = false;
    if (failure.status === 403 && failure.code === 'not_authenticated') {
      this.api.clearSession();
      this.sessionLost.emit('The setup session ended; enter the setup token again. What you entered is still here.');
      return;
    }
    this.errors = failure.fields;
    this.codes = failure.codes;
    // The admin's password may be refused for the page only: then the page gets a field of its own.
    if (failure.fields['worker.ui_password']?.length) this.confirm.same = false;
    // Field messages are shown on their fields (a worker refusal repeats its
    // message on one); 409, 500 and a field-less 400 show the message.
    const hasFields = Object.keys(failure.fields).length > 0;
    this.message = hasFields ? '' : failure.message;
    const place = this.advanced ? this.place : placeOfErrors(failure.fields, this.form.mode);
    if (place && place !== this.place) {
      this.forced = place === 'advanced';
      this.focusNext = 'field';
      this.placeChange.emit(place);
    } else {
      afterNextRender(() => {
        if (!focusFirstRefused(this.host)) this.summary?.nativeElement.focus();
      }, { injector: this.injector });
    }
  }

  /** Moves the focus to the summary line once it is drawn. */
  private focusSummary(): void {
    afterNextRender(() => this.summary?.nativeElement.focus(), { injector: this.injector });
  }
}
