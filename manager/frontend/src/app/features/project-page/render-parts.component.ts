// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ChangeDetectionStrategy, Component, computed, inject, input, output, signal } from '@angular/core';
import { takeUntilDestroyed, toObservable } from '@angular/core/rxjs-interop';
import { MatButtonModule } from '@angular/material/button';
import { MatCheckboxModule } from '@angular/material/checkbox';
import { MatDialog } from '@angular/material/dialog';
import { combineLatest, tap } from 'rxjs';
import { AuthService } from '../../core/services/auth.service';
import { attemptNote } from '../../core/services/job-attempt.util';
import { Job, JobService } from '../../core/services/job.service';
import { ProjectRender } from '../../core/services/project-renders.service';
import { JobErrorMessageComponent } from '../projects/job-error-message.component';
import { askWhenMoved } from './ask-when-moved.util';
import { PART_STATES, formatTime, partName, partTone } from './part-text.util';
import { PictureDialogComponent, PictureDialogData } from './picture-dialog.component';
import { RenderActionsService } from './render-actions.service';
import { rowFocusKeeper } from './row-focus.util';

const PAGE = 25;

/**
 * Every frame or tile of a render, a page at a time: how it stands, why it failed, how long it took. Read when
 * it is opened and again when the render has moved on.
 */
@Component({
  selector: 'app-render-parts',
  standalone: true,
  imports: [MatButtonModule, MatCheckboxModule, JobErrorMessageComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <mat-checkbox class="only-failed" [checked]="onlyFailed()" (change)="onlyFailed.set($event.checked); page.set(0)">Only failed</mat-checkbox>
    @if (parts() === null) {
      <p class="quiet">{{ failed() ? 'The list could not be read. It is asked for again.' : 'Loading...' }}</p>
    } @else if (!parts()!.length) {
      <p class="quiet">{{ empty() }}</p>
    } @else {
      <div class="table-scroll">
        <table>
          <thead><tr>
            <th scope="col">{{ render().kind === 'tiled' ? 'Tile' : 'Frame' }}</th><th scope="col">State</th>
            @if (auth.isAdmin) { <th scope="col">Machine</th> }
            <th scope="col">Render time</th><th scope="col"><span class="cdk-visually-hidden">Actions</span></th>
          </tr></thead>
          <tbody>
            @for (part of rows(); track part.id) {
              <tr>
                <th scope="row">{{ name(part) }}</th>
                <td>
                  <span class="part-state" [style.color]="'var(--' + tone(part) + ')'">{{ state(part) }}</span>
                  @if (part.status === 'ERROR') { <app-job-error-message [message]="part.error_message" /> }
                  @else if (attempts(part); as note) { <div class="quiet">{{ note }}</div> }
                </td>
                @if (auth.isAdmin) { <td>{{ part.assigned_worker_name || part.assigned_worker_hostname || '' }}</td> }
                <td>{{ time(part) }}</td>
                <td class="do">
                  @if (part.status === 'ERROR' || part.status === 'CANCELED') {
                    <button mat-button type="button" class="again" [attr.aria-label]="'Try again: ' + name(part)" (click)="retry(part)">Try again</button>
                  } @else if (part.output_file) {
                    <button mat-button type="button" class="view" [attr.aria-label]="'Show ' + name(part)" (click)="view(part)">Show</button>
                  }
                </td>
              </tr>
            }
          </tbody>
        </table>
      </div>
      @if (pages() > 1) {
        <div class="pages">
          <button mat-button type="button" class="previous" [attr.aria-disabled]="!at()" (click)="go(-1)">Previous</button>
          <span role="status">{{ from() }} to {{ from() + rows().length - 1 }} of {{ parts()!.length }}</span>
          <button mat-button type="button" class="next" [attr.aria-disabled]="at() >= pages() - 1" (click)="go(1)">Next</button>
        </div>
      }
    }
  `,
  styles: [`
    table { width: 100%; border-collapse: collapse; font-size: 14px; }
    th, td { padding: 6px 12px 6px 0; border-bottom: 1px solid var(--line); text-align: left; }
    thead th { color: var(--dim); font-size: 13px; }
    tbody th { font-weight: 600; white-space: nowrap; }
    .do { padding: 0; text-align: right; white-space: nowrap; }
    .part-state { font-weight: 600; }
    .quiet { color: var(--dim); font-size: 13px; }
    .pages { display: flex; align-items: center; justify-content: center; gap: 12px; margin-top: 8px; font-size: 13px; }
    [aria-disabled='true'] { opacity: .5; }
    @media (max-width: 599.98px) {
      thead { display: none; }
      tr { display: flex; flex-wrap: wrap; align-items: baseline; gap: 2px 12px; padding: 8px 0; border-bottom: 1px solid var(--line); }
      th, td { padding: 0; border: 0; }
      .do { margin-left: auto; }
    }
  `],
})
export class RenderPartsComponent {
  protected readonly auth = inject(AuthService);
  private readonly jobs = inject(JobService);
  private readonly actions = inject(RenderActionsService);
  private readonly dialog = inject(MatDialog);

  readonly render = input.required<ProjectRender>();
  readonly projectId = input.required<string>();
  readonly changed = output<void>();

  protected readonly onlyFailed = signal(false);
  protected readonly page = signal(0);
  protected readonly parts = signal<Job[] | null>(null);
  protected readonly failed = signal(false);
  /** Counts what was done here, so that the list is read again after it. */
  private round = 0;

  protected readonly pages = computed(() => Math.ceil((this.parts()?.length ?? 0) / PAGE));
  /** The list may have become shorter than the page somebody was on. */
  protected readonly at = computed(() => Math.max(0, Math.min(this.page(), this.pages() - 1)));
  protected readonly rows = computed(() => (this.parts() ?? []).slice(this.at() * PAGE, (this.at() + 1) * PAGE));
  protected readonly from = computed(() => this.at() * PAGE + 1);

  constructor() {
    const keepFocus = rowFocusKeeper('.again', '.only-failed input');
    askWhenMoved(
      combineLatest([toObservable(this.render), toObservable(this.onlyFailed)]),
      ([{ id, state, done, failed }, onlyFailed]) => [id, state, done, failed, onlyFailed, this.round].join(),
      ([{ kind, id }, onlyFailed]) => this.jobs.list({
        ...(kind === 'tiled' ? { tiled_job: id } : { animation: Number(id) }), ...(onlyFailed ? { status: 'ERROR' } : {}),
      }).pipe(tap({ error: () => this.failed.set(true) })),
    ).pipe(takeUntilDestroyed()).subscribe(parts => {
      keepFocus();
      this.failed.set(false);
      this.parts.set(parts.sort((a, b) => a.start_frame - b.start_frame || a.id - b.id));
    });
  }

  /** Tiles that were all rendered but could not be joined fail the picture, not a part. */
  protected readonly empty = computed(() => {
    const { state, failed, reason } = this.render();
    if (!this.onlyFailed()) return 'Nothing here yet.';
    if (state !== 'failed' && !failed) return 'Nothing failed.';
    return reason ? 'No single part failed; the reason is above.' : 'No single part failed.';
  });

  protected name(part: Job): string { return partName(part.name, this.render().name); }
  protected state(part: Job): string { return part.status === 'QUEUED' && part.is_paused ? 'Paused' : PART_STATES[part.status] ?? part.status; }
  protected tone(part: Job): string { return partTone(part); }
  protected attempts(part: Job): string | null { return attemptNote(part); }
  protected time(part: Job): string { return formatTime(part.render_time_seconds); }

  protected go(step: number): void {
    const next = this.at() + step;
    if (next >= 0 && next < this.pages()) this.page.set(next);
  }

  protected retry({ id, name, priority }: Job): void {
    this.actions.run('retry', { kind: 'single', id: String(id), name, state: 'failed', priority, actions: ['retry'] }, this.projectId())
      .subscribe(() => {
        this.round++;
        this.changed.emit();
      });
  }

  protected view(part: Job): void {
    const data: PictureDialogData = {
      title: `${this.render().name}, ${this.name(part).toLowerCase()}`, image: part.output_file!, thumbnail: part.thumbnail,
    };
    this.dialog.open(PictureDialogComponent, { data, maxWidth: '95vw' });
  }
}
