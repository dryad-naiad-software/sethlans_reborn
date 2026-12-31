// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, EventEmitter, Input, Output, inject } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { finalize } from 'rxjs';
import { ProjectDetail } from '../../core/services/project.service';
import { ProjectActionsService } from '../../shared/project-card/project-actions.service';

/**
 * PP-6: the project's Pause / Resume button (one button, its label follows `is_paused`).
 * The answer carries the project, which goes to the page. A 409 means someone else changed
 * the project: show the server's error text and ask the page to reload it.
 */
@Component({
  selector: 'app-project-pause-button',
  standalone: true,
  imports: [MatButtonModule, MatIconModule],
  template: `
    @if (!paused || resumeAllowed) {
      <button mat-stroked-button class="pause-toggle" (click)="toggle()" [disabled]="busy">
        <mat-icon>{{ paused ? 'play_arrow' : 'pause' }}</mat-icon>
        {{ paused ? 'Resume' : 'Pause' }}
      </button>
    }
  `,
})
export class ProjectPauseButtonComponent {
  @Input({ required: true }) projectId!: string;
  @Input() paused = false;
  /** False hides Resume (an Unreal project needs the Unreal tick to be resumed); Pause is always offered. */
  @Input() resumeAllowed = true;
  /** The server's project after a successful pause or resume. */
  @Output() projectChange = new EventEmitter<ProjectDetail>();
  /** Someone else changed the project (409); reload it. */
  @Output() reload = new EventEmitter<void>();

  busy = false;
  private readonly actions = inject(ProjectActionsService);

  toggle(): void {
    this.busy = true;
    this.actions.togglePause(this.projectId, this.paused).pipe(finalize(() => { this.busy = false; }))
      .subscribe(project => project ? this.projectChange.emit(project) : this.reload.emit());
  }
}
