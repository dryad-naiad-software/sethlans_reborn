// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { DOCUMENT } from '@angular/common';
import { Injectable, inject } from '@angular/core';
import { MatDialog } from '@angular/material/dialog';
import { MatSnackBar } from '@angular/material/snack-bar';
import { EMPTY, Observable, catchError, concatMap, defer, filter, from, map, of, switchMap, tap, toArray } from 'rxjs';
import { AnimationService } from '../../core/services/animation.service';
import { JobService } from '../../core/services/job.service';
import { JobPriority } from '../../core/services/priority.util';
import { ProjectRender, ProjectRendersService, RenderAction } from '../../core/services/project-renders.service';
import { SequenceService, sequenceErrorText } from '../../core/services/sequence.service';
import { TiledJobService } from '../../core/services/tiled-job.service';
import { ConfirmDialogComponent, ConfirmDialogData } from '../../shared/confirm-dialog.component';
import { PriorityDialogComponent, PriorityDialogData } from '../../shared/priority-dialog.component';

/** What an action needs to know of a render, or of one part of it (which is a single one). */
export type RenderTarget = Pick<ProjectRender, 'kind' | 'id' | 'name' | 'state' | 'priority' | 'actions'>;

const DONE_TEXT: Partial<Record<RenderAction, string>> = {
  pause: 'Paused', resume: 'Resumed', cancel: 'Canceled', retry: 'Failed parts wait to be rendered again',
  retry_assembly: 'Tiles joined again', delete: 'Deleted', priority: 'Priority set',
};

/** Does what the server offers for a render, with the question before it and the message after it. */
@Injectable({ providedIn: 'root' })
export class RenderActionsService {
  private readonly animations = inject(AnimationService);
  private readonly tiled = inject(TiledJobService);
  private readonly jobs = inject(JobService);
  private readonly sequences = inject(SequenceService);
  private readonly renders = inject(ProjectRendersService);
  private readonly dialog = inject(MatDialog);
  private readonly snackBar = inject(MatSnackBar);
  private readonly document = inject(DOCUMENT);

  /**
   * Answers once when the list should be read again: also after a refusal, whose text is shown, because
   * something changed meanwhile. Ends without an answer when the person said no.
   */
  run(action: RenderAction, render: RenderTarget, projectId: string): Observable<void> {
    return this.asked(action, render).pipe(
      switchMap(choice => this.call(action, render, projectId, choice)),
      tap(() => {
        const text = action === 'retry' && render.state === 'canceled' ? 'Missing parts wait to be rendered again' : DONE_TEXT[action];
        if (text) this.say(text, 3000);
      }),
      map(() => undefined),
      catchError((error: unknown) => {
        if (error instanceof ShotsRefused) this.say(error.message, 10000);
        else this.say(sequenceErrorText(error, 'That did not work. Try again.'), 5000);
        return of(undefined);
      }),
    );
  }

  /** The question some actions need first; answers the priority where one was chosen. */
  private asked(action: RenderAction, render: RenderTarget): Observable<JobPriority | null> {
    if (action === 'priority') {
      const data: PriorityDialogData = { name: render.name, current: render.priority };
      return this.dialog.open(PriorityDialogComponent, { data }).afterClosed()
        .pipe(filter((choice: unknown): choice is JobPriority => typeof choice === 'number'));
    }
    const question = this.question(action, render);
    if (!question) return of(null);
    return this.dialog.open(ConfirmDialogComponent, { data: question }).afterClosed()
      .pipe(filter((sure: unknown) => sure === true), map(() => null));
  }

  private question(action: RenderAction, { kind, name, state }: RenderTarget): ConfirmDialogData | null {
    if (action === 'cancel' && (kind !== 'single' || state === 'rendering')) {
      const kept = { animation: ' Finished frames stay.', tiled: ' Finished tiles stay.', sequence: ' Finished frames stay.', single: '' };
      return {
        title: 'Cancel render', confirmText: 'Cancel render', dismissText: 'Keep it going',
        message: `Cancel "${name}"? What renders now is stopped.${kept[kind]}`,
      };
    }
    if (action !== 'delete') return null;
    const what = { animation: 'all its frames and videos', sequence: 'its frames, videos and sound', tiled: 'its picture', single: 'its picture' };
    return {
      title: 'Delete render', confirmText: 'Delete',
      message: `Delete "${name}" with ${what[kind]}? This cannot be undone.`,
    };
  }

  private call(action: RenderAction, render: RenderTarget, projectId: string, choice: JobPriority | null): Observable<unknown> {
    if (action === 'download') return this.download(render, projectId);
    switch (render.kind) {
      case 'animation': return this.onParent(action, this.animations, Number(render.id), choice);
      case 'tiled': return this.onParent(action, this.tiled, render.id, choice);
      case 'sequence': return this.onSequence(action, Number(render.id), choice);
      case 'single': return this.onJob(action, Number(render.id), choice);
    }
  }

  private onParent<T extends number | string>(
    action: RenderAction, service: ParentService<T>, id: T, choice: JobPriority | null,
  ): Observable<unknown> {
    switch (action) {
      case 'pause': return service.pause(id);
      case 'resume': return service.unpause(id);
      case 'cancel': return service.cancel(id);
      case 'retry': return service.requeue(id);
      case 'retry_assembly': return service.retryAssembly(id);
      case 'delete': return service.delete(id);
      case 'priority': return service.setPriority(id, choice!);
      default: return EMPTY;
    }
  }

  private onJob(action: RenderAction, id: number, choice: JobPriority | null): Observable<unknown> {
    switch (action) {
      case 'pause': return this.jobs.pause(id);
      case 'resume': return this.jobs.unpause(id);
      case 'cancel': return this.jobs.cancel(id);
      case 'retry': return this.jobs.requeue(id);
      case 'delete': return this.jobs.delete(id);
      case 'priority': return this.jobs.setPriority(id, choice!);
      default: return EMPTY;
    }
  }

  private onSequence(action: RenderAction, id: number, choice: JobPriority | null): Observable<unknown> {
    switch (action) {
      case 'cancel': return this.sequences.cancel(id);
      case 'retry': return this.retryShots(id);
      case 'delete': return this.sequences.delete(id);
      case 'priority': return this.sequences.setPriority(id, choice!);
      default: return EMPTY;
    }
  }

  /** A sequence is tried again shot by shot; one that is refused does not hold up the others. */
  private retryShots(id: number): Observable<unknown> {
    return this.sequences.get(id).pipe(
      switchMap(({ shots }) => from((shots ?? []).filter(({ status }) => status === 'ERROR' || status === 'CANCELED'))),
      concatMap(({ index, name }) => this.sequences.rerenderShot(id, index).pipe(
        map(() => null), catchError((error: unknown) => of({ name, text: sequenceErrorText(error, 'not possible now') })))),
      toArray(),
      tap(answers => {
        const refused = answers.filter(answer => answer !== null);
        if (refused.length) throw new ShotsRefused(refused, answers.length);
      }));
  }

  private download({ kind, id }: RenderTarget, projectId: string): Observable<unknown> {
    if (kind === 'animation') return defer(() => of(this.save(this.animations.downloadUrl(Number(id)))));
    if (kind === 'sequence') return defer(() => of(this.save(this.sequences.downloadUrl(Number(id), 'frames'))));
    return this.renders.pictures(projectId, { kind, id }, 1).pipe(tap(({ pictures }) => {
      const image = pictures[0]?.image;
      if (image) this.save(image); else this.say('There is no picture to download.', 5000);
    }));
  }

  /** As a click on a download link, so that the browser saves it with the session's cookie. */
  private save(url: string): void {
    const link = this.document.createElement('a');
    link.href = url;
    link.download = '';
    link.click();
  }

  private say(text: string, duration: number): void { this.snackBar.open(text, 'Dismiss', { duration }); }
}

/** Some shots of a sequence were not taken for another render; those with the same reason are named together. */
class ShotsRefused extends Error {
  constructor(refused: readonly { name: string; text: string }[], all: number) {
    const reasons = [...new Set(refused.map(({ text }) => text))]
      .map(text => `${refused.filter(one => one.text === text).map(({ name }) => name).join(', ')}: ${text}`);
    super(`${refused.length} of ${all} shots not tried again. ${reasons.join(' ')}`);
  }
}

/** What the services of animations and tiled images have in common. */
interface ParentService<T> {
  pause(id: T): Observable<unknown>;
  unpause(id: T): Observable<unknown>;
  cancel(id: T): Observable<unknown>;
  requeue(id: T): Observable<unknown>;
  retryAssembly(id: T): Observable<unknown>;
  delete(id: T): Observable<unknown>;
  setPriority(id: T, priority: JobPriority): Observable<unknown>;
}
