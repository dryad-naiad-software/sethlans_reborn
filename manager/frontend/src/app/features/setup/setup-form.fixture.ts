// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { SetupApiService } from './setup-api.service';
import { SetupFormComponent } from './setup-form.component';
import { SetupStepId } from './setup-steps';
import { setupForm } from './setup.fixtures';
import { FieldErrors, PasswordConfirm, SetupFailure, SetupForm } from './setup.types';

export function failure(status: number, code: string, message: string, fields: FieldErrors = {}): SetupFailure {
  return { status, code, message, fields, codes: {} };
}

/** The form with a filled account, on a page that follows it as the real one does. */
export class FormHarness {
  readonly fixture: ComponentFixture<SetupFormComponent>;
  readonly component: SetupFormComponent;
  readonly form: SetupForm = setupForm();
  readonly confirm: PasswordConfirm = { admin: 'pw-admin', worker: '', same: true };
  readonly places: SetupStepId[] = [];

  constructor(api: Partial<SetupApiService>) {
    TestBed.configureTestingModule({
      imports: [SetupFormComponent, NoopAnimationsModule],
      providers: [{ provide: SetupApiService, useValue: api }],
    });
    this.fixture = TestBed.createComponent(SetupFormComponent);
    this.component = this.fixture.componentInstance;
    Object.assign(this.form.admin, { username: 'ada', password: 'pw-admin' });
    for (const change of [this.component.placeChange, this.component.placeCorrected]) {
      change.subscribe(place => {
        this.places.push(place);
        this.fixture.componentRef.setInput('place', place);
      });
    }
    this.component.moreChange.subscribe(more => this.fixture.componentRef.setInput('more', more));
    this.fixture.componentRef.setInput('form', this.form);
    this.fixture.componentRef.setInput('confirm', this.confirm);
    this.fixture.componentRef.setInput('proposed', { workerName: this.form.worker.name, dataPath: this.form.data_folder.path });
  }

  find(selector: string): HTMLElement | null { return this.fixture.nativeElement.querySelector(selector); }
  text(selector: string): string { return this.find(selector)?.textContent ?? ''; }

  /** Draws the changes and runs the afterNextRender that moves the focus. */
  draw(): void {
    this.fixture.detectChanges();
    TestBed.tick();
    this.fixture.detectChanges();
  }

  show(place: SetupStepId): void {
    this.fixture.componentRef.setInput('place', place);
    this.draw();
  }

  /** Twice: a refusal draws the message, changes the place and draws that. */
  click(selector: string): void {
    this.find(selector)!.click();
    this.draw();
    this.draw();
  }
}
