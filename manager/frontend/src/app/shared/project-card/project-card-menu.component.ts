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
    <button type="button" class="more-button" [matMenuTriggerFor]="menu" (menuClosed)="closed()"
            [attr.aria-label]="'More for ' + project().name">
      <mat-icon aria-hidden="true">more_horiz</mat-icon>
    </button>
    <mat-menu #menu="matMenu" xPosition="before">
      @if (!project().is_paused || resumable()) {
        <button mat-menu-item type="button" class="pause-toggle" [disabled]="busy()" (click)="picked = 'pause'">
          {{ project().is_paused ? 'Resume' : 'Pause' }}
        </button>
      }
      <button mat-menu-item type="button" class="delete" (click)="picked = 'delete'">Delete</button>
    </mat-menu>
  `,
})
export class ProjectCardMenuComponent {
  private readonly actions = inject(ProjectActionsService);

  readonly project = input.required<ProjectDetail>();
  /** Something was done to the project; the page reads its list again. */
  readonly changed = output<void>();
  readonly deleted = output<void>();

  protected readonly busy = signal(false);
  protected readonly resumable = computed(() => this.actions.mayResume(this.project()));

  /** Done once the menu has closed and given the focus back, so that the dialog can return it to the button. */
  protected picked: 'pause' | 'delete' | null = null;

  protected closed(): void {
    const picked = this.picked;
    this.picked = null;
    if (picked === 'pause') this.togglePause();
    else if (picked === 'delete') this.delete();
  }

  private togglePause(): void {
    this.busy.set(true);
    this.actions.togglePause(this.project().id, this.project().is_paused === true)
      .pipe(finalize(() => this.busy.set(false)))
      .subscribe(() => this.changed.emit());
  }

  private delete(): void {
    this.actions.delete(this.project()).subscribe(() => this.deleted.emit());
  }
}
