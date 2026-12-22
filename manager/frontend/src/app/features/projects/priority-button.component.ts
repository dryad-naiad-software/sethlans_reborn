// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, EventEmitter, Input, Output, inject } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatDialog } from '@angular/material/dialog';
import { MatIconModule } from '@angular/material/icon';
import { MatSnackBar } from '@angular/material/snack-bar';
import { Observable, filter, switchMap } from 'rxjs';
import { JobService } from '../../core/services/job.service';
import { TiledJobService } from '../../core/services/tiled-job.service';
import { AnimationService, animationVideoErrorText } from '../../core/services/animation.service';
import { SequenceService } from '../../core/services/sequence.service';
import { AuthService } from '../../core/services/auth.service';
import { JobPriority, PriorityChanged, mayChangePriority } from '../../core/services/priority.util';
import { PriorityDialogComponent, PriorityDialogData } from '../../shared/priority-dialog.component';

export type PriorityTarget = 'job' | 'tiled' | 'animation' | 'sequence';

/**
 * The "Priority..." action of a job, tiled job, animation or sequence version: opens the
 * priority dialog, posts the choice, then asks the page to reload the row (the answer
 * carries no resource body). A refusal (409 or 400) shows the server's `detail`.
 */
@Component({
  selector: 'app-priority-button',
  standalone: true,
  imports: [MatButtonModule, MatIconModule],
  template: `
    @if (allowed) {
      <button mat-icon-button class="priority-button" (click)="open()" aria-label="Change priority">
        <mat-icon>low_priority</mat-icon>
      </button>
    }
  `,
  styles: [`button { opacity: 0.7; } button:hover { opacity: 1; }`],
})
export class PriorityButtonComponent {
  @Input({ required: true }) kind!: PriorityTarget;
  @Input({ required: true }) id!: number | string;
  @Input() name = '';
  @Input() current: JobPriority = 1;
  /** The work is Unreal: the action needs the Unreal tick (sequence versions always are). */
  @Input() unreal = false;
  /** The priority was set; reload the row. */
  @Output() changed = new EventEmitter<void>();

  private readonly auth = inject(AuthService);
  private readonly jobs = inject(JobService);
  private readonly tiled = inject(TiledJobService);
  private readonly animations = inject(AnimationService);
  private readonly sequences = inject(SequenceService);
  private readonly dialog = inject(MatDialog);
  private readonly snackBar = inject(MatSnackBar);

  /** A person has no priority action on work at High or Urgent, nor on Unreal work without the tick (UR-WEB-6); read live. */
  get allowed(): boolean {
    const unreal = this.unreal || this.kind === 'sequence';
    return mayChangePriority(this.auth.isAdmin, this.current) && (!unreal || this.auth.canSendUnreal);
  }

  open(): void {
    const data: PriorityDialogData = { name: this.name, current: this.current };
    this.dialog.open(PriorityDialogComponent, { data }).afterClosed().pipe(
      filter((p: unknown): p is JobPriority => typeof p === 'number'),
      switchMap(p => this.post(p)),
    ).subscribe({
      next: () => {
        this.snackBar.open('Priority set', 'Dismiss', { duration: 3000 });
        this.changed.emit();
      },
      error: (err: unknown) => this.snackBar.open(
        animationVideoErrorText(err, 'Failed to set priority'), 'Dismiss', { duration: 5000 }),
    });
  }

  private post(priority: JobPriority): Observable<PriorityChanged> {
    switch (this.kind) {
      case 'tiled': return this.tiled.setPriority(this.id as string, priority);
      case 'animation': return this.animations.setPriority(this.id as number, priority);
      case 'sequence': return this.sequences.setPriority(this.id as number, priority);
      default: return this.jobs.setPriority(this.id as number, priority);
    }
  }
}
