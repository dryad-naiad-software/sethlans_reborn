// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import {
  Component, ElementRef, EventEmitter, Injector, Input, OnChanges, Output, SimpleChanges, ViewChild,
  afterNextRender, inject,
} from '@angular/core';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { focusFirstRefused } from './focus-field.util';
import { SetupApiService } from './setup-api.service';
import { otherErrors } from './setup-errors';
import { SetupIntroComponent } from './setup-intro.component';
import { SetupStepId, placeOfErrors, sharesPassword, stepRefused } from './setup-steps';
import { SetupStepsViewComponent } from './setup-steps-view.component';
import {
  FieldCodes, FieldErrors, FinishInfo, PasswordConfirm, SetupFailure, SetupForm, SetupProposed,
} from './setup.types';

/** The one form, asked in steps and sent once, at the end. */
@Component({
  selector: 'app-setup-form',
  standalone: true,
  imports: [MatProgressSpinnerModule, SetupIntroComponent, SetupStepsViewComponent],
  templateUrl: './setup-form.component.html',
  styles: [`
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
  /** The step the address names. */
  @Input({ required: true }) place!: SetupStepId;
  /** "More settings" in the last step is open. */
  @Input() more = false;
  @Output() moreChange = new EventEmitter<boolean>();
  /** Something to say above the place that is shown first. */
  @Input() note = '';
  @Output() placeChange = new EventEmitter<SetupStepId>();
  /** Another step has to be shown than the address names. */
  @Output() placeCorrected = new EventEmitter<SetupStepId>();
  @Output() finished = new EventEmitter<FinishInfo>();
  /** The session expired or was replaced: the page asks for the token again. */
  @Output() sessionLost = new EventEmitter<string>();

  errors: FieldErrors = {};
  codes: FieldCodes = {};
  message = '';
  submitting = false;
  firstPlace?: SetupStepId;
  /** The next place is shown for a refused field, which then takes the focus. */
  private focusField = false;

  /** The one alert line after a failed submit: the message, or the "need a change" line. */
  @ViewChild('summary') private summary?: ElementRef<HTMLElement>;
  @ViewChild(SetupStepsViewComponent, { static: true }) private readonly steps!: SetupStepsViewComponent;

  ngOnChanges(changes: SimpleChanges): void {
    if (!changes['place']) return;
    this.firstPlace ??= this.place;
    const field = this.focusField;
    this.focusField = false;
    afterNextRender(() => {
      if (!field || !focusFirstRefused(this.host)) this.steps.focusHeading();
    }, { injector: this.injector });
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
    return stepRefused(this.errors, this.place, this.form.mode);
  }

  submit(): void {
    if (this.submitting) return;
    this.errors = {};
    this.codes = {};
    this.message = '';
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
    // Also when an earlier step comes first: its message is in sight once the last step is back.
    if (stepRefused(failure.fields, 'check', this.form.mode)) this.moreChange.emit(true);
    const place = placeOfErrors(failure.fields, this.form.mode);
    if (place && place !== this.place) {
      this.focusField = true;
      this.placeChange.emit(place);
    } else {
      afterNextRender(() => {
        if (!focusFirstRefused(this.host)) this.summary?.nativeElement.focus();
      }, { injector: this.injector });
    }
  }
}
