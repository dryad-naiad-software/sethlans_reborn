// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, Input } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { errorsFor, sectionsFor } from './setup-errors';
import { SetupFieldErrorsComponent } from './setup-field-errors.component';
import { FieldCodes, FieldErrors, PasswordConfirm, SetupForm, SetupProposed } from './setup.types';
import { SetupAdminSectionComponent } from './sections/setup-admin-section.component';
import { SetupCardsComponent } from './sections/setup-cards.component';
import { SetupDataFolderSectionComponent } from './sections/setup-data-folder-section.component';
import { SetupDatabaseFieldsComponent } from './sections/setup-database-fields.component';
import { SetupManagerSectionComponent } from './sections/setup-manager-section.component';
import { SetupModeSectionComponent } from './sections/setup-mode-section.component';
import { SetupPagePasswordComponent } from './sections/setup-page-password.component';
import { SetupServerSectionComponent } from './sections/setup-server-section.component';
import { SetupUnrealSectionComponent } from './sections/setup-unreal-section.component';

/** Everything on one page, by what the computer shall do. The parts are the ones the steps show, and more. */
@Component({
  selector: 'app-setup-advanced-view',
  standalone: true,
  imports: [FormsModule, MatFormFieldModule, MatInputModule, SetupFieldErrorsComponent, SetupAdminSectionComponent,
    SetupCardsComponent, SetupDataFolderSectionComponent, SetupDatabaseFieldsComponent, SetupManagerSectionComponent,
    SetupModeSectionComponent, SetupPagePasswordComponent, SetupServerSectionComponent, SetupUnrealSectionComponent],
  template: `
    <section class="form-card">
      <h2>This computer</h2>
      <app-setup-mode-section [form]="form" [errors]="errors" />
    </section>
    @if (shows('manager')) {
      <section class="form-card">
        <h2>Manager</h2>
        <app-setup-manager-section [form]="form" [errors]="errors" />
      </section>
    }
    @if (shows('worker')) {
      <section class="form-card">
        <h2>Rendering</h2>
        <mat-form-field class="full-width">
          <mat-label>Name of this computer in Sethlans</mat-label>
          <input matInput name="worker-name" [(ngModel)]="form.worker.name" maxlength="63" />
        </mat-form-field>
        <app-setup-field-errors [messages]="err('worker.name')" />
        <app-setup-cards [form]="form" [errors]="errors" [details]="true" />
        <app-setup-unreal-section [form]="form" [errors]="errors" [details]="true" />
      </section>
    }
    @if (shows('admin')) {
      <section class="form-card">
        <h2>Admin account</h2>
        <app-setup-admin-section [form]="form" [errors]="errors" [codes]="codes" [confirm]="confirm" />
      </section>
    }
    @if (shows('worker')) {
      <section class="form-card">
        <h2>This computer's page</h2>
        <app-setup-page-password [form]="form" [errors]="errors" [confirm]="confirm" />
      </section>
    }
    <section class="form-card">
      <h2>Data folder</h2>
      <app-setup-data-folder-section [form]="form" [errors]="errors" [proposed]="proposed" />
    </section>
    @if (shows('advanced')) {
      <section class="form-card">
        <h2>Network</h2>
        <app-setup-server-section [form]="form" [errors]="errors" />
      </section>
      <section class="form-card">
        <h2>Database</h2>
        <app-setup-database-fields [form]="form" [errors]="errors" />
      </section>
    }
  `,
})
export class SetupAdvancedViewComponent {
  @Input({ required: true }) form!: SetupForm;
  @Input() errors: FieldErrors = {};
  @Input() codes: FieldCodes = {};
  @Input({ required: true }) confirm!: PasswordConfirm;
  @Input({ required: true }) proposed!: SetupProposed;

  err(key: string): string[] {
    return errorsFor(this.errors, key);
  }

  shows(section: string): boolean {
    return sectionsFor(this.form.mode).includes(section);
  }
}
