// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, EventEmitter, Input, Output, inject } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatSnackBar, MatSnackBarModule } from '@angular/material/snack-bar';
import { MatDialog, MatDialogModule } from '@angular/material/dialog';
import { Observable, filter, switchMap } from 'rxjs';
import { AuthService } from '../../core/services/auth.service';
import { JobService } from '../../core/services/job.service';
import { TiledJobService } from '../../core/services/tiled-job.service';
import { AnimationService, animationVideoErrorText } from '../../core/services/animation.service';
import { ConfirmDialogComponent, ConfirmDialogData } from '../../shared/confirm-dialog.component';
import { JobTableRow } from './project-jobs-table.util';
import { PriorityButtonComponent } from './priority-button.component';

@Component({
  selector: 'app-project-job-actions',
  standalone: true,
  imports: [MatButtonModule, MatIconModule, MatSnackBarModule, MatDialogModule, PriorityButtonComponent],
  template: `
    @if (row.status === 'DONE' && (row.outputFile || row.type === 'animation')) {
      <button mat-icon-button (click)="viewResult.emit(row)" aria-label="View result">
        <mat-icon>visibility</mat-icon>
      </button>
    }
    @if (row.type === 'single') {
      @if (row.status === 'QUEUED') {
        <button mat-icon-button (click)="onPause()" aria-label="Pause job">
          <mat-icon>pause</mat-icon>
        </button>
      }
      @if (row.status === 'PAUSED' && mayAct) {
        <button mat-icon-button (click)="onUnpause()" aria-label="Resume job">
          <mat-icon>play_arrow</mat-icon>
        </button>
      }
      @if (row.status === 'QUEUED' || row.status === 'RENDERING' || row.status === 'PAUSED') {
        <button mat-icon-button (click)="onCancel()" aria-label="Cancel job">
          <mat-icon>cancel</mat-icon>
        </button>
      }
      @if ((row.status === 'ERROR' || row.status === 'CANCELED') && mayAct) {
        <button mat-icon-button (click)="onRequeue()" aria-label="Requeue job">
          <mat-icon>replay</mat-icon>
        </button>
      }
    }
    @if (row.type === 'tiled' || row.type === 'animation') {
      @if (row.status === 'QUEUED' || row.status === 'RENDERING') {
        <button mat-icon-button (click)="onCascadePause()" aria-label="Pause all child jobs">
          <mat-icon>pause</mat-icon>
        </button>
      }
      @if (row.status === 'QUEUED' || row.status === 'RENDERING') {
        <button mat-icon-button (click)="onCascadeUnpause()" aria-label="Resume all child jobs">
          <mat-icon>play_arrow</mat-icon>
        </button>
      }
      @if (row.status === 'ERROR' || row.status === 'CANCELED') {
        <button mat-icon-button (click)="onCascadeRequeue()" aria-label="Requeue failed child jobs">
          <mat-icon>replay</mat-icon>
        </button>
      }
    }
    @if (row.standalone && (row.status === 'QUEUED' || row.status === 'RENDERING' || row.status === 'PAUSED' || row.status === 'ASSEMBLING')) {
      <app-priority-button [kind]="row.type === 'single' ? 'job' : row.type" [id]="row.id"
        [name]="row.name" [current]="row.priority" [unreal]="row.unreal === true" (changed)="priorityChanged.emit()" />
    }
    <button mat-icon-button (click)="onDelete()" aria-label="Delete job">
      <mat-icon>delete</mat-icon>
    </button>
  `,
  styles: [`
    :host { display: flex; gap: 0; align-items: center; }
    button { opacity: 0.7; }
    button:hover { opacity: 1; }
  `],
})
export class ProjectJobActionsComponent {
  @Input() row!: JobTableRow;
  @Output() canceled = new EventEmitter<void>();
  @Output() requeued = new EventEmitter<void>();
  @Output() deleted = new EventEmitter<void>();
  @Output() paused = new EventEmitter<void>();
  @Output() unpaused = new EventEmitter<void>();
  @Output() priorityChanged = new EventEmitter<void>();
  @Output() viewResult = new EventEmitter<JobTableRow>();

  private readonly auth = inject(AuthService);
  private readonly jobService = inject(JobService);
  private readonly tiledJobService = inject(TiledJobService);
  private readonly animationService = inject(AnimationService);
  private readonly snackBar = inject(MatSnackBar);
  private readonly dialog = inject(MatDialog);

  /** Resume and Requeue of an Unreal job are refused without the Unreal tick (UR-WEB-6). */
  get mayAct(): boolean { return !this.row.unreal || this.auth.canSendUnreal; }
  onPause(): void {
    this.jobService.pause(this.row.id as number).subscribe({
      next: () => {
        this.snackBar.open('Job paused', 'Dismiss', { duration: 3000 });
        this.paused.emit();
      },
      error: () => this.snackBar.open('Failed to pause job', 'Dismiss', { duration: 5000 }),
    });
  }

  onUnpause(): void {
    this.jobService.unpause(this.row.id as number).subscribe({
      next: () => {
        this.snackBar.open('Job resumed', 'Dismiss', { duration: 3000 });
        this.unpaused.emit();
      },
      error: () => this.snackBar.open('Failed to resume job', 'Dismiss', { duration: 5000 }),
    });
  }

  onCascadePause(): void {
    if (this.row.type === 'tiled') {
      this.tiledJobService.pause(this.row.id as string).subscribe({
        next: (res) => {
          this.snackBar.open(`Paused ${res.paused} jobs`, 'Dismiss', { duration: 3000 });
          this.paused.emit();
        },
        error: () => this.snackBar.open('Failed to pause jobs', 'Dismiss', { duration: 5000 }),
      });
    } else {
      this.animationService.pause(this.row.id as number).subscribe({
        next: (res) => {
          this.snackBar.open(`Paused ${res.paused} jobs`, 'Dismiss', { duration: 3000 });
          this.paused.emit();
        },
        error: () => this.snackBar.open('Failed to pause jobs', 'Dismiss', { duration: 5000 }),
      });
    }
  }

  onCascadeUnpause(): void {
    if (this.row.type === 'tiled') {
      this.tiledJobService.unpause(this.row.id as string).subscribe({
        next: (res) => {
          this.snackBar.open(`Resumed ${res.unpaused} jobs`, 'Dismiss', { duration: 3000 });
          this.unpaused.emit();
        },
        error: () => this.snackBar.open('Failed to resume jobs', 'Dismiss', { duration: 5000 }),
      });
    } else {
      this.animationService.unpause(this.row.id as number).subscribe({
        next: (res) => {
          this.snackBar.open(`Resumed ${res.unpaused} jobs`, 'Dismiss', { duration: 3000 });
          this.unpaused.emit();
        },
        error: () => this.snackBar.open('Failed to resume jobs', 'Dismiss', { duration: 5000 }),
      });
    }
  }

  onCascadeRequeue(): void {
    if (this.row.type === 'tiled') {
      this.tiledJobService.requeue(this.row.id as string).subscribe({
        next: (res) => {
          this.snackBar.open(`Requeued ${res.requeued} jobs`, 'Dismiss', { duration: 3000 });
          this.requeued.emit();
        },
        error: () => this.snackBar.open('Failed to requeue jobs', 'Dismiss', { duration: 5000 }),
      });
    } else {
      this.animationService.requeue(this.row.id as number).subscribe({
        next: (res) => {
          this.snackBar.open(`Requeued ${res.requeued} jobs`, 'Dismiss', { duration: 3000 });
          this.requeued.emit();
        },
        error: () => this.snackBar.open('Failed to requeue jobs', 'Dismiss', { duration: 5000 }),
      });
    }
  }

  onCancel(): void {
    const jobId = this.row.id as number;
    if (this.row.status === 'RENDERING') {
      const data: ConfirmDialogData = {
        title: 'Cancel Job',
        message: 'This will stop the in-progress render. Continue?',
      };
      this.dialog.open(ConfirmDialogComponent, { data }).afterClosed().pipe(
        filter((confirmed: boolean) => confirmed === true),
        switchMap(() => this.jobService.cancel(jobId)),
      ).subscribe({
        next: () => {
          this.snackBar.open('Job canceled', 'Dismiss', { duration: 3000 });
          this.canceled.emit();
        },
        error: () => this.snackBar.open('Failed to cancel job', 'Dismiss', { duration: 5000 }),
      });
    } else {
      this.jobService.cancel(jobId).subscribe({
        next: () => {
          this.snackBar.open('Job canceled', 'Dismiss', { duration: 3000 });
          this.canceled.emit();
        },
        error: () => this.snackBar.open('Failed to cancel job', 'Dismiss', { duration: 5000 }),
      });
    }
  }

  onRequeue(): void {
    this.jobService.requeue(this.row.id as number).subscribe({
      next: () => {
        this.snackBar.open('Job requeued', 'Dismiss', { duration: 3000 });
        this.requeued.emit();
      },
      error: () => this.snackBar.open('Failed to requeue job', 'Dismiss', { duration: 5000 }),
    });
  }

  onDelete(): void {
    const typeLabel = this.row.type === 'animation' ? 'animation'
      : this.row.type === 'tiled' ? 'tiled job' : 'job';
    const message = this.row.status === 'DONE'
      ? `This render completed successfully. Are you sure you want to delete this ${typeLabel}?`
      : `Delete this ${typeLabel}? This cannot be undone.`;
    const data: ConfirmDialogData = { title: `Delete ${typeLabel}`, message };
    this.dialog.open(ConfirmDialogComponent, { data }).afterClosed().pipe(
      filter((confirmed: boolean) => confirmed === true),
      switchMap(() => this.deleteByType()),
    ).subscribe({
      next: () => {
        this.snackBar.open(`${typeLabel.charAt(0).toUpperCase() + typeLabel.slice(1)} deleted`, 'Dismiss', { duration: 3000 });
        this.deleted.emit();
      },
      // The server's {"error"} text, e.g. a 409 while a video of the animation builds.
      error: (err: unknown) => this.snackBar.open(
        animationVideoErrorText(err, `Failed to delete ${typeLabel}`), 'Dismiss', { duration: 5000 }),
    });
  }

  private deleteByType(): Observable<void> {
    switch (this.row.type) {
      case 'tiled':
        return this.tiledJobService.delete(this.row.id as string);
      case 'animation':
        return this.animationService.delete(this.row.id as number);
      default:
        return this.jobService.delete(this.row.id as number);
    }
  }
}
