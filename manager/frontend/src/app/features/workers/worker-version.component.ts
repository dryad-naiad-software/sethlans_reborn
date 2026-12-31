// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, DestroyRef, inject, input, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatIconModule } from '@angular/material/icon';
import { Worker } from '../../core/services/worker.service';
import { ManagerVersionService } from '../../core/services/manager-version.service';

/** A worker's Sethlans version and, when it is not the manager's, a mark (FR-VC-5). Nothing is refused. */
@Component({
  selector: 'app-worker-version',
  standalone: true,
  imports: [MatIconModule],
  template: `
    @switch (worker().version_status) {
      @case ('different') {
        <span class="version-text">Version {{ worker().software_version }}</span>
        <span class="version-mark" role="note">
          <mat-icon class="version-icon" aria-hidden="true">warning</mat-icon>
          Not the manager's version@if (managerVersion()) { ({{ managerVersion() }}) }
        </span>
      }
      @case ('same') {
        <span class="version-text">Version {{ worker().software_version }}</span>
      }
      @default {
        <span class="version-unknown">Version unknown</span>
      }
    }
  `,
  styles: [`
    :host { display: block; font-size: 12px; color: var(--dim); }
    .version-mark { color: var(--hold); margin-left: 6px; }
    .version-icon { font-size: 14px; width: 14px; height: 14px; vertical-align: text-bottom; }
  `],
})
export class WorkerVersionComponent {
  readonly worker = input.required<Worker>();
  readonly managerVersion = signal('');

  constructor() {
    inject(ManagerVersionService).version()
      .pipe(takeUntilDestroyed(inject(DestroyRef)))
      .subscribe(v => this.managerVersion.set(v));
  }
}
