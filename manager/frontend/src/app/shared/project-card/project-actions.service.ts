// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { HttpErrorResponse } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { MatDialog } from '@angular/material/dialog';
import { MatSnackBar } from '@angular/material/snack-bar';
import { EMPTY, Observable, catchError, filter, map, of, switchMap, tap } from 'rxjs';
import { AuthService } from '../../core/services/auth.service';
import { ProjectDetail, ProjectService } from '../../core/services/project.service';
import { serverErrorText } from '../../core/services/server-error-text.util';
import { ConfirmDialogComponent } from '../confirm-dialog.component';
import { deleteProjectDialog } from '../owner-text.util';

/** Pause, resume and delete a project, with the messages that go with them. */
@Injectable({ providedIn: 'root' })
export class ProjectActionsService {
  private readonly projects = inject(ProjectService);
  private readonly auth = inject(AuthService);
  private readonly dialog = inject(MatDialog);
  private readonly snackBar = inject(MatSnackBar);

  /** An Unreal project needs the Unreal tick to be resumed; pausing is always allowed. */
  mayResume(project: ProjectDetail): boolean {
    return project.renderer !== 'UNREAL' || this.auth.canSendUnreal;
  }

  /**
   * Answers the project as the server has it now; `null` when somebody else changed it first (409), so it
   * should be read again. Any other refusal ends without an answer. The server's text of a refusal is shown.
   */
  togglePause(id: string, paused: boolean): Observable<ProjectDetail | null> {
    const call = paused ? this.projects.unpauseProject(id) : this.projects.pauseProject(id);
    return call.pipe(catchError((err: unknown) => {
      this.refused(err, paused ? 'Failed to resume project' : 'Failed to pause project');
      return (err as HttpErrorResponse | null)?.status === 409 ? of(null) : EMPTY;
    }));
  }

  /** Asks first; answers once when the project is gone, and not at all otherwise. */
  delete(project: ProjectDetail): Observable<void> {
    const data = deleteProjectDialog(project, this.auth.isAdmin);
    return this.dialog.open(ConfirmDialogComponent, { data }).afterClosed().pipe(
      filter((confirmed: boolean) => confirmed === true),
      switchMap(() => this.projects.delete(project.id)),
      tap(() => this.snackBar.open('Project deleted', 'Dismiss', { duration: 3000 })),
      map(() => undefined),
      catchError((err: unknown) => {
        this.refused(err, 'Failed to delete project');
        return EMPTY;
      }),
    );
  }

  private refused(err: unknown, fallback: string): void {
    this.snackBar.open(serverErrorText(err, fallback), 'Dismiss', { duration: 5000 });
  }
}
