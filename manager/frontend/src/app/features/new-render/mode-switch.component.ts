// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, computed, inject, input, output, signal } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatCheckboxChange, MatCheckboxModule } from '@angular/material/checkbox';
import { AuthService } from '../../core/services/auth.service';
import { NewProjectMode } from './render-draft.util';

/** To the other way of the form, and "Always start here" for the one that is shown. */
@Component({
  selector: 'app-mode-switch',
  standalone: true,
  imports: [MatButtonModule, MatCheckboxModule],
  template: `
    <mat-checkbox class="always" [checked]="stored() === mode()" (change)="save($event)">Always start here</mat-checkbox>
    <button mat-stroked-button type="button" class="other-mode" (click)="switched.emit(other())">
      {{ mode() === 'guided' ? 'Advanced mode' : 'Guided' }}
    </button>
    @if (failed()) { <p class="bad-text" role="alert">The choice could not be saved.</p> }
  `,
  styles: [`
    :host { display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: 4px 12px; }
    p { flex-basis: 100%; margin: 0; text-align: right; }
  `],
})
export class ModeSwitchComponent {
  private readonly auth = inject(AuthService);
  readonly mode = input.required<NewProjectMode>();
  readonly switched = output<NewProjectMode>();

  protected readonly stored = computed(() => this.auth.user?.new_project_mode ?? 'guided');
  protected readonly other = computed<NewProjectMode>(() => this.mode() === 'guided' ? 'advanced' : 'guided');
  protected readonly failed = signal(false);

  protected save(change: MatCheckboxChange): void {
    this.failed.set(false);
    this.auth.setNewProjectMode(change.checked ? this.mode() : this.other()).subscribe({
      error: () => {
        this.failed.set(true);
        change.source.checked = !change.checked;
      },
    });
  }
}
