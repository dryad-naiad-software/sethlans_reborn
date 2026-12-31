// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, Input, OnInit } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatCheckboxModule } from '@angular/material/checkbox';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { Choice, ChoiceCardsComponent } from '../../../shared/choice-cards.component';
import { SetupFieldErrorsComponent } from '../setup-field-errors.component';
import { errorsFor } from '../setup-errors';
import { enrolledName } from '../setup-summary';
import { DiscoveredManager, FieldErrors, SetupForm } from '../setup.types';

/** The value of the "Another address" card. */
const OTHER = 'other';

/**
 * The manager a computer that only renders works for: the one it belongs to already, one found
 * on the network (name, host, the address contacted, id, port), or a typed address (trimmed on
 * submit), with its enrollment key.
 */
@Component({
  selector: 'app-setup-manager-section',
  standalone: true,
  imports: [FormsModule, MatCheckboxModule, MatFormFieldModule, MatInputModule, ChoiceCardsComponent,
    SetupFieldErrorsComponent],
  template: `
    @let manager = form.manager;
    <app-setup-field-errors [messages]="err('manager')" />
    @if (form.enrollment) {
      <mat-checkbox class="setup-block" [(ngModel)]="manager.keep_enrollment">Stay with {{ enrolledName() }}</mat-checkbox>
    }
    <app-setup-field-errors [messages]="err('manager.keep_enrollment')" />
    @if (!manager.keep_enrollment) {
      @if (form.managers.length) {
        <app-choice-cards class="managers" legend="Managers found in your network" [choices]="choices()"
                          [value]="typed ? other : manager.url || null" (chosen)="pick($event)" />
      } @else {
        <p class="setup-note">No manager was found in your network. Type its address.</p>
      }
      @if (typed) {
        <mat-form-field class="full-width">
          <mat-label>Manager address</mat-label>
          <input matInput [ngModel]="manager.url" (ngModelChange)="choose($event)"
                 placeholder="https://host:8080" autocomplete="off" spellcheck="false" />
        </mat-form-field>
      }
      <app-setup-field-errors [messages]="err('manager.url').concat(err('manager.name'))" />
      <mat-form-field class="full-width" subscriptSizing="dynamic">
        <mat-label>Enrollment key</mat-label>
        <input matInput [(ngModel)]="manager.enrollment_key" autocomplete="off" spellcheck="false" />
        <mat-hint>On the manager, open Machines and choose "Add a machine" to find it: 16 letters and digits.</mat-hint>
      </mat-form-field>
      <app-setup-field-errors [messages]="err('manager.enrollment_key')" />
    }
  `,
})
export class SetupManagerSectionComponent implements OnInit {
  @Input({ required: true }) form!: SetupForm;
  @Input() errors: FieldErrors = {};

  readonly other = OTHER;
  /** The address is typed: chosen so, or there is nothing to pick from. */
  typed = false;

  ngOnInit(): void {
    const url = this.form.manager.url.trim();
    this.typed = !this.form.managers.length || (url !== '' && !this.found(url));
  }

  err(key: string): string[] {
    return errorsFor(this.errors, key);
  }

  choices(): Choice<string>[] {
    const found = this.form.managers.map((entry, index) => ({
      // One without an address cannot be chosen; the value only keeps it apart from "none chosen".
      value: entry.url ?? `none-${index}`, title: entry.name || 'Unnamed manager', disabled: !entry.url,
      detail: [`${entry.host || entry.ip}, port ${entry.port}`, entry.url || 'no address to contact',
        `id ${entry.manager_id}${entry.version ? `, version ${entry.version}` : ''}`].join('\n'),
    }));
    return [...found, { value: OTHER, title: 'Another address', detail: 'Type the address of the manager.' }];
  }

  pick(value: string): void {
    this.typed = value === OTHER;
    this.choose(this.typed ? '' : value);
  }

  /** A picked or typed address; the name goes with one of the list only. */
  choose(url: string): void {
    this.form.manager.url = url;
    this.form.manager.name = this.found(url.trim())?.name ?? '';
  }

  enrolledName(): string {
    return enrolledName(this.form);
  }

  private found(url: string): DiscoveredManager | undefined {
    return this.form.managers.find(entry => entry.url !== null && entry.url === url);
  }
}
