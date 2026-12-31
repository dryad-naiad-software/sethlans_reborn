// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ChangeDetectionStrategy, Component, computed, inject, input, output, signal } from '@angular/core';
import { MatIconModule } from '@angular/material/icon';
import { MatMenuModule } from '@angular/material/menu';
import { finalize } from 'rxjs';
import { ProjectDetail } from '../../core/services/project.service';
import { ProjectActionsService } from './project-actions.service';

/** The "..." of a project card: Pause or Resume, and Delete. */
@Component({
  selector: 'app-project-card-menu',
  standalone: true,
  imports: [MatIconModule, MatMenuModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <button type="button" class="more" [matMenuTriggerFor]="menu" [attr.aria-label]="'More for ' + project().name">
      <mat-icon aria-hidden="true">more_horiz</mat-icon>
    </button>
    <mat-menu #menu="matMenu" xPosition="before">
      @if (!project().is_paused || resumable()) {
        <button mat-menu-item type="button" class="pause-toggle" [disabled]="busy()" (click)="togglePause()">
          {{ project().is_paused ? 'Resume' : 'Pause' }}
        </button>
      }
      <button mat-menu-item type="button" class="delete" (click)="delete()">Delete</button>
    </mat-menu>
  `,
  styles: [`
    .more {
      display: flex; align-items: center; justify-content: center; width: 32px; height: 32px; padding: 0;
      border: 0; border-radius: 6px; background: none; color: var(--dim); cursor: pointer;
    }
    .more:hover { background: var(--track); color: var(--ink); }
    @media (pointer: coarse) { .more { width: 44px; height: 44px; } }
  `],
})
export class ProjectCardMenuComponent {
  private readonly actions = inject(ProjectActionsService);

  readonly project = input.required<ProjectDetail>();
  /** Something was done to the project; the page reads its list again. */
  readonly changed = output<void>();
  readonly deleted = output<void>();

  protected readonly busy = signal(false);
  protected readonly resumable = computed(() => this.actions.mayResume(this.project()));

  protected togglePause(): void {
    this.busy.set(true);
    this.actions.togglePause(this.project().id, this.project().is_paused === true)
      .pipe(finalize(() => this.busy.set(false)))
      .subscribe(() => this.changed.emit());
  }

  protected delete(): void {
    this.actions.delete(this.project()).subscribe(() => this.deleted.emit());
  }
}
