// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, EventEmitter, Input, Output } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { errorsFor } from '../setup-errors';
import { SetupFieldErrorsComponent } from '../setup-field-errors.component';
import { unusualSettings } from '../setup-summary';
import { FieldErrors, SetupForm, SetupProposed } from '../setup.types';
import { SetupDataFolderSectionComponent } from './setup-data-folder-section.component';
import { SetupDatabaseFieldsComponent } from './setup-database-fields.component';
import { SetupServerSectionComponent } from './setup-server-section.component';

/**
 * What most people leave as it is, folded away. Closed it is one line that says what is inside,
 * and below it every setting that is not as usual.
 */
@Component({
  selector: 'app-setup-more-settings',
  standalone: true,
  imports: [FormsModule, MatFormFieldModule, MatInputModule, SetupFieldErrorsComponent,
    SetupDataFolderSectionComponent, SetupDatabaseFieldsComponent, SetupServerSectionComponent],
  template: `
    <details #box [open]="open" (toggle)="openChange.emit(box.open)">
      <summary><span class="title">More settings:</span> {{ inside() }}</summary>
      <!-- Enter in one of these fields must not finish the setup. -->
      <div class="fields" (keydown.enter)="$event.preventDefault()">
        <h3>Files</h3>
        <app-setup-data-folder-section [form]="form" [errors]="errors" [proposed]="proposed" />
        @if (renders()) {
          <h3>This computer</h3>
          <mat-form-field class="full-width">
            <mat-label>Name of this computer in Sethlans</mat-label>
            <input matInput name="worker-name" [(ngModel)]="form.worker.name" maxlength="63" />
          </mat-form-field>
          <app-setup-field-errors [messages]="nameErrors()" />
        }
        @if (manages()) {
          <h3>Network</h3>
          <app-setup-server-section [form]="form" [errors]="errors" />
          <h3>Database</h3>
          <app-setup-database-fields [form]="form" [errors]="errors" />
        }
      </div>
    </details>
    @if (!open && unusual().length) {
      <ul class="unusual" aria-label="Changed under More settings">
        @for (text of unusual(); track text) { <li>{{ text }}</li> }
      </ul>
    }
  `,
  styles: [`
    :host { display: block; }
    summary { padding: 12px 0; color: var(--dim); font-size: 14px; cursor: pointer; }
    .title { color: var(--run); }
    .fields { padding: 4px 0 12px; }
    /* Below a field there is room for its hint already; below the line about free space there is none. */
    h3 { margin: 4px 0 10px; font-size: 15px; }
    app-setup-data-folder-section + h3 { margin-top: 24px; }
    .unusual { margin: 0 0 12px; padding: 0 0 0 16px; list-style: none; font-size: 14px; }
  `],
})
export class SetupMoreSettingsComponent {
  @Input({ required: true }) form!: SetupForm;
  @Input() errors: FieldErrors = {};
  @Input({ required: true }) proposed!: SetupProposed;
  @Input() open = false;
  @Output() openChange = new EventEmitter<boolean>();

  renders(): boolean { return this.form.mode !== 'manager'; }
  manages(): boolean { return this.form.mode !== 'worker'; }

  inside(): string {
    return ['where files are kept', ...(this.renders() ? ["this computer's name"] : []),
      ...(this.manages() ? ['network', 'database'] : [])].join(', ');
  }

  unusual(): string[] { return unusualSettings(this.form, this.proposed); }
  nameErrors(): string[] { return errorsFor(this.errors, 'worker.name'); }
}
