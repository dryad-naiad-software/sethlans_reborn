// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, Input } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatSelectModule } from '@angular/material/select';
import { SetupFieldErrorsComponent } from '../setup-field-errors.component';
import { errorsFor } from '../setup-errors';
import { FieldErrors, SetupForm } from '../setup.types';

const BIND_LABELS: Record<string, string> = {
  '0.0.0.0': '0.0.0.0 (every network)',
  '127.0.0.1': '127.0.0.1 (this computer only)',
};

/** Where the manager can be reached: bind address and port. */
@Component({
  selector: 'app-setup-server-section',
  standalone: true,
  imports: [FormsModule, MatFormFieldModule, MatInputModule, MatSelectModule, SetupFieldErrorsComponent],
  template: `
    <app-setup-field-errors [messages]="err('server')" />
    <mat-form-field class="full-width">
      <mat-label>Bind address</mat-label>
      <mat-select [(ngModel)]="form.server.host">
        @for (address of form.bind_addresses; track address) {
          <mat-option [value]="address">{{ bindLabel(address) }}</mat-option>
        }
      </mat-select>
    </mat-form-field>
    <app-setup-field-errors [messages]="err('server.host')" />
    <mat-form-field class="full-width">
      <mat-label>Port</mat-label>
      <input matInput type="number" min="1024" max="65535" [(ngModel)]="form.server.port" />
    </mat-form-field>
    <app-setup-field-errors [messages]="err('server.port')" />
  `,
})
export class SetupServerSectionComponent {
  @Input({ required: true }) form!: SetupForm;
  @Input() errors: FieldErrors = {};

  err(key: string): string[] {
    return errorsFor(this.errors, key);
  }

  bindLabel(address: string): string {
    return BIND_LABELS[address] ?? address;
  }
}
