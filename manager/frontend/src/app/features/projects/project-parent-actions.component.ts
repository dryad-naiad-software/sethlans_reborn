// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, EventEmitter, Input, Output, inject } from '@angular/core';
import { HttpErrorResponse } from '@angular/common/http';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatSnackBar, MatSnackBarModule } from '@angular/material/snack-bar';
import { AuthService } from '../../core/services/auth.service';
import { TiledJobService } from '../../core/services/tiled-job.service';
import { AnimationService } from '../../core/services/animation.service';
import { serverErrorText } from '../../core/services/server-error-text.util';
import { JobTableRow } from './project-jobs-table.util';

/** The actions on a tiled job or animation row that reach its child jobs or assemblies. */
@Component({
  selector: 'app-project-parent-actions',
  standalone: true,
  imports: [MatButtonModule, MatIconModule, MatSnackBarModule],
  template: `
    @if (row.status === 'QUEUED' || row.status === 'RENDERING') {
      <button mat-icon-button (click)="onCascadePause()" aria-label="Pause all child jobs">
        <mat-icon>pause</mat-icon>
      </button>
      <button mat-icon-button (click)="onCascadeUnpause()" aria-label="Resume all child jobs">
        <mat-icon>play_arrow</mat-icon>
      </button>
    }
    @if (row.status === 'ERROR' || row.status === 'CANCELED') {
      <button mat-icon-button (click)="onCascadeRequeue()" aria-label="Requeue failed child jobs">
        <mat-icon>replay</mat-icon>
      </button>
    }
    @if (row.status === 'ERROR' && row.assemblyFailed && auth.isAdmin) {
      <button mat-icon-button (click)="onRetryAssembly()" [disabled]="retrying" aria-label="Retry image assembly">
        <mat-icon>build</mat-icon>
      </button>
    }
  `,
  styles: [`
    :host { display: contents; }
    button { opacity: 0.7; }
    button:hover { opacity: 1; }
  `],
})
export class ProjectParentActionsComponent {
  @Input() row!: JobTableRow;
  @Output() requeued = new EventEmitter<void>();
  @Output() paused = new EventEmitter<void>();
  @Output() unpaused = new EventEmitter<void>();

  readonly auth = inject(AuthService);
  private readonly tiledJobService = inject(TiledJobService);
  private readonly animationService = inject(AnimationService);
  private readonly snackBar = inject(MatSnackBar);

  retrying = false;

  onCascadePause(): void {
    const request$ = this.row.type === 'tiled'
      ? this.tiledJobService.pause(this.row.id as string)
      : this.animationService.pause(this.row.id as number);
    request$.subscribe({
      next: (res) => {
        this.notify(`Paused ${res.paused} jobs`);
        this.paused.emit();
      },
      error: () => this.notify('Failed to pause jobs', 5000),
    });
  }

  onCascadeUnpause(): void {
    const request$ = this.row.type === 'tiled'
      ? this.tiledJobService.unpause(this.row.id as string)
      : this.animationService.unpause(this.row.id as number);
    request$.subscribe({
      next: (res) => {
        this.notify(`Resumed ${res.unpaused} jobs`);
        this.unpaused.emit();
      },
      error: () => this.notify('Failed to resume jobs', 5000),
    });
  }

  onCascadeRequeue(): void {
    const request$ = this.row.type === 'tiled'
      ? this.tiledJobService.requeue(this.row.id as string)
      : this.animationService.requeue(this.row.id as number);
    request$.subscribe({
      next: (res) => {
        this.notify(`Requeued ${res.requeued} jobs`);
        this.requeued.emit();
      },
      error: (err: HttpErrorResponse) => this.notifyRefusal(err, 'Failed to requeue jobs'),
    });
  }

  /** The answer comes once the assembly has run, however it ended: the row is read again for that. */
  onRetryAssembly(): void {
    this.retrying = true;
    const request$ = this.row.type === 'tiled'
      ? this.tiledJobService.retryAssembly(this.row.id as string)
      : this.animationService.retryAssembly(this.row.id as number);
    request$.subscribe({
      next: () => {
        this.retrying = false;
        this.notify('Assembly run again');
        this.requeued.emit();
      },
      error: (err: HttpErrorResponse) => {
        this.retrying = false;
        this.notifyRefusal(err, 'Failed to run the assembly again');
        this.requeued.emit();
      },
    });
  }

  /** A 409 carries a sentence for the person; any other failure gets the general text. */
  private notifyRefusal(err: HttpErrorResponse, fallback: string): void {
    this.notify(err.status === 409 ? serverErrorText(err, fallback) : fallback, 5000);
  }

  private notify(message: string, duration = 3000): void {
    this.snackBar.open(message, 'Dismiss', { duration });
  }
}
