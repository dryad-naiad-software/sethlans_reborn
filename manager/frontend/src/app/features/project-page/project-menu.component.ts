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
        <button mat-menu-item type="button" class="pause-toggle" [disabled]="busy()" (click)="picked = 'pause'">
          {{ project().is_paused ? 'Resume project' : 'Pause project' }}
        </button>
      }
      <button mat-menu-item type="button" class="cancel-all" [disabled]="!hasOpen()" (click)="picked = 'cancel'">Cancel all open renders</button>
      <button mat-menu-item type="button" class="about" (click)="picked = 'about'">
        {{ project().renderer === 'UNREAL' ? 'Project details' : 'Scene details' }}
      </button>
      <button mat-menu-item type="button" class="delete" (click)="picked = 'delete'">Delete project</button>
    </mat-menu>
  `,
})
export class ProjectMenuComponent {
  private readonly actions = inject(ProjectActionsService);
  private readonly projects = inject(ProjectService);
  private readonly dialog = inject(MatDialog);
  private readonly snackBar = inject(MatSnackBar);

  readonly project = input.required<ProjectDetail>();
  /** Something waits or renders, or may: of an Unreal project the shots may still be being read. */
  readonly hasOpen = input(true);

  readonly changed = output<void>();
  readonly deleted = output<void>();
  readonly about = output<void>();

  protected readonly busy = signal(false);
  protected readonly resumable = computed(() => this.actions.mayResume(this.project()));

  /** Done once the menu has closed and given the focus back, so that a dialog can return it to the button. */
  protected picked: 'pause' | 'cancel' | 'about' | 'delete' | null = null;

  protected closed(): void {
    const picked = this.picked;
    this.picked = null;
    switch (picked) {
      case 'pause': return this.togglePause();
      case 'cancel': return this.cancelAll();
      case 'about': return this.about.emit();
      case 'delete': return this.delete();
    }
  }

  /** Also asked for by the render on top while the project is paused. */
  togglePause(): void {
    if (this.busy()) return;
    this.busy.set(true);
    this.actions.togglePause(this.project().id, this.project().is_paused === true)
      .pipe(finalize(() => this.busy.set(false))).subscribe(() => this.changed.emit());
  }

  private cancelAll(): void {
    const data: ConfirmDialogData = {
      title: 'Cancel all open renders', confirmText: 'Cancel renders', dismissText: 'Keep them going',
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

  private delete(): void { this.actions.delete(this.project()).subscribe(() => this.deleted.emit()); }

  private say(text: string, duration: number): void { this.snackBar.open(text, 'Dismiss', { duration }); }
}
