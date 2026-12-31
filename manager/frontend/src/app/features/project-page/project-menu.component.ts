// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ChangeDetectionStrategy, Component, computed, inject, input, output, signal } from '@angular/core';
import { MatDialog } from '@angular/material/dialog';
import { MatIconModule } from '@angular/material/icon';
import { MatMenuModule } from '@angular/material/menu';
import { MatSnackBar } from '@angular/material/snack-bar';
import { filter, finalize, switchMap } from 'rxjs';
import { ProjectDetail, ProjectService } from '../../core/services/project.service';
import { sequenceErrorText } from '../../core/services/sequence.service';
import { ConfirmDialogComponent, ConfirmDialogData } from '../../shared/confirm-dialog.component';
import { ProjectActionsService } from '../../shared/project-card/project-actions.service';

/** The "..." beside the project's name: what concerns the project as a whole. */
@Component({
  selector: 'app-project-menu',
  standalone: true,
  imports: [MatIconModule, MatMenuModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <button type="button" class="more-button" [matMenuTriggerFor]="menu" (menuClosed)="closed()" [attr.aria-label]="'More for ' + project().name">
      <mat-icon aria-hidden="true">more_horiz</mat-icon>
    </button>
    <mat-menu #menu="matMenu" xPosition="before">
      @if (!project().is_paused || resumable()) {
        <button mat-menu-item type="button" class="pause-toggle" [disabled]="busy()" (click)="togglePause()">
          {{ project().is_paused ? 'Resume project' : 'Pause project' }}
        </button>
      }
      <button mat-menu-item type="button" class="cancel-all" [disabled]="!hasOpen()" (click)="cancelAll()">Cancel all open renders</button>
      <button mat-menu-item type="button" class="about" (click)="aboutAsked = true">
        {{ project().renderer === 'UNREAL' ? 'Project details' : 'Scene details' }}
      </button>
      <button mat-menu-item type="button" class="delete" (click)="delete()">Delete project</button>
    </mat-menu>
  `,
})
export class ProjectMenuComponent {
  private readonly actions = inject(ProjectActionsService);
  private readonly projects = inject(ProjectService);
  private readonly dialog = inject(MatDialog);
  private readonly snackBar = inject(MatSnackBar);

  readonly project = input.required<ProjectDetail>();
  /** Something waits or renders. */
  readonly hasOpen = input(true);

  readonly changed = output<void>();
  readonly deleted = output<void>();
  readonly about = output<void>();

  protected readonly busy = signal(false);
  protected readonly resumable = computed(() => this.actions.mayResume(this.project()));

  /** Only once the menu has given the focus back, so that the page can move it to the details. */
  protected aboutAsked = false;

  protected closed(): void {
    if (this.aboutAsked) this.about.emit();
    this.aboutAsked = false;
  }

  /** Also asked for by the render on top while the project is paused. */
  togglePause(): void {
    if (this.busy()) return;
    this.busy.set(true);
    this.actions.togglePause(this.project().id, this.project().is_paused === true)
      .pipe(finalize(() => this.busy.set(false))).subscribe(() => this.changed.emit());
  }

  protected cancelAll(): void {
    const data: ConfirmDialogData = {
      title: 'Cancel all open renders', confirmText: 'Cancel renders',
      message: 'Cancel everything of this project that waits, is paused or renders now?',
    };
    this.dialog.open(ConfirmDialogComponent, { data }).afterClosed().pipe(
      filter((sure: unknown) => sure === true),
      switchMap(() => this.projects.cancelAllJobs(this.project().id)),
    ).subscribe({
      next: ({ canceled }) => {
        this.say(`Canceled ${canceled.toLocaleString('en-US')} ${canceled === 1 ? 'part' : 'parts'}`, 3000);
        this.changed.emit();
      },
      error: (error: unknown) => this.say(sequenceErrorText(error, 'The renders could not be canceled'), 5000),
    });
  }

  protected delete(): void { this.actions.delete(this.project()).subscribe(() => this.deleted.emit()); }

  private say(text: string, duration: number): void { this.snackBar.open(text, 'Dismiss', { duration }); }
}
