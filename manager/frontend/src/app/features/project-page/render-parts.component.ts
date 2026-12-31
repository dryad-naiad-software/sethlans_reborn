// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ChangeDetectionStrategy, Component, computed, inject, input, output, signal } from '@angular/core';
import { takeUntilDestroyed, toObservable } from '@angular/core/rxjs-interop';
import { MatButtonModule } from '@angular/material/button';
import { MatCheckboxModule } from '@angular/material/checkbox';
import { MatDialog } from '@angular/material/dialog';
import { map, tap } from 'rxjs';
import { AuthService } from '../../core/services/auth.service';
import { ProjectRender, ProjectRendersService, RenderPiece, RenderPieces } from '../../core/services/project-renders.service';
import { stateText, stateTone } from '../../shared/project-card/project-card.util';
import { JobErrorMessageComponent } from '../projects/job-error-message.component';
import { askWhenMoved } from './ask-when-moved.util';
import { formatTime, machineText } from './part-text.util';
import { PictureDialogComponent, PictureDialogData } from './picture-dialog.component';
import { RenderActionsService } from './render-actions.service';
import { rowFocusKeeper } from './row-focus.util';
import { ShowLogComponent } from './show-log.component';

const PAGE = 25;

/**
 * Every frame or tile of a render, a page at a time: how it stands, why it failed, how long it took. Read when
 * it is opened, at every refresh while the render goes on, and after that when it has changed. Always the whole
 * page that is shown: a row may move by one when tiles are joined or fail to be.
 */
@Component({
  selector: 'app-render-parts',
  standalone: true,
  imports: [MatButtonModule, MatCheckboxModule, JobErrorMessageComponent, ShowLogComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <mat-checkbox class="only-failed" [checked]="onlyFailed()" (change)="onlyFailed.set($event.checked); page.set(0)">Only failed</mat-checkbox>
    @if (unread()) {
      <p class="quiet" role="status">The list could not be read. It is asked for again.</p>
    }
    @if (shown() === null) {
      @if (!unread()) { <p class="quiet">Loading...</p> }
    } @else if (!rows().length) {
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
                <th scope="row">{{ part.name }}</th>
                <td class="how">
                  <span class="part-state" [style.color]="'var(--' + tone(part.state) + ')'">{{ text(part.state) }}</span>
                  @if (part.reason) { <app-job-error-message [message]="part.reason" /> }
                  @else if (part.attempt_note) { <div class="quiet">{{ part.attempt_note }}</div> }
                </td>
                @if (auth.isAdmin) { <td class="machine">{{ machine(part.machine, part.rendered_on) }}</td> }
                <td class="time">{{ time(part.render_time_seconds) }}</td>
                <td class="do">
                  @if (part.job !== null && hasLog(part)) {
                    <app-show-log [job]="part.job" [name]="part.name" [title]="titleOf(part)" />
                  }
                  @if (part.job !== null && part.actions.includes('retry')) {
                    <button mat-button type="button" class="again" [attr.aria-label]="'Try again: ' + part.name" (click)="retry(part)">Try again</button>
                  } @else if (part.image) {
                    <button mat-button type="button" class="view" [attr.aria-label]="'Show ' + part.name" (click)="view(part)">Show</button>
                  }
                </td>
              </tr>
            }
          </tbody>
        </table>
      </div>
      @if (pages() > 1) {
        <div class="pages">
          <button mat-button type="button" class="previous" [attr.aria-disabled]="!page()" (click)="go(-1)">Previous</button>
          <span role="status">{{ from() }} to {{ from() + rows().length - 1 }} of {{ shown()!.count }}</span>
          <button mat-button type="button" class="next" [attr.aria-disabled]="page() >= pages() - 1" (click)="go(1)">Next</button>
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
    /* Two buttons stand below each other where the machine needs the room. */
    @media (max-width: 959.98px) {
      .do { white-space: normal; }
      .do > * { white-space: nowrap; }
    }
    @media (max-width: 599.98px) {
      thead { display: none; }
      tr {
        display: grid; grid-template-columns: auto auto minmax(0, 1fr) auto; align-items: center; gap: 0 12px;
        padding: 4px 0; border-bottom: 1px solid var(--line);
      }
      th, td { padding: 0; border: 0; }
      .how { display: contents; }
      .machine, .time { grid-row: 2; color: var(--dim); font-size: 13px; overflow-wrap: anywhere; }
      .time { grid-column: 1; }
      .machine { grid-column: 2 / 4; }
      .do { grid-area: 1 / 4 / 3; display: flex; flex-direction: column; align-items: flex-end; }
      .how app-job-error-message, .how .quiet { grid-area: 3 / 1 / auto / -1; }
    }
  `],
})
export class RenderPartsComponent {
  protected readonly auth = inject(AuthService);
  private readonly service = inject(ProjectRendersService);
  private readonly actions = inject(RenderActionsService);
  private readonly dialog = inject(MatDialog);

  readonly render = input.required<ProjectRender>();
  readonly projectId = input.required<string>();
  readonly changed = output<void>();

  protected readonly onlyFailed = signal(false);
  protected readonly page = signal(0);
  /** The page that was read last, and which one it is. */
  protected readonly shown = signal<RenderPieces & { page: number } | null>(null);
  protected readonly unread = signal(false);
  /** Part of what the list is asked for with: another number asks again. */
  private round = 0;

  protected readonly rows = computed(() => this.shown()?.results ?? []);
  protected readonly pages = computed(() => Math.ceil((this.shown()?.count ?? 0) / PAGE));
  protected readonly from = computed(() => (this.shown()?.page ?? 0) * PAGE + 1);

  constructor() {
    const keepFocus = rowFocusKeeper('.again', '.only-failed input');
    askWhenMoved(
      toObservable(computed(() => ({ render: this.render(), onlyFailed: this.onlyFailed(), page: this.page() }))),
      ({ render: { state, done, failed }, onlyFailed, page }) => {
        if (['rendering', 'waiting', 'paused', 'assembling'].includes(state)) this.round++;
        return [state, done, failed, onlyFailed, page, this.round].join();
      },
      ({ render, onlyFailed: failed, page }) => this.service.pieces(this.projectId(), render, { limit: PAGE, offset: page * PAGE, failed })
        .pipe(map(answer => ({ ...answer, page })), tap({ error: () => this.unread.set(true) })),
    ).pipe(takeUntilDestroyed()).subscribe(answer => {
      this.unread.set(false);
      const last = Math.max(0, Math.ceil(answer.count / PAGE) - 1);
      // The list became shorter than the page somebody is on: back to its end, which is always a smaller page.
      if (answer.page > last) return this.page.set(last);
      keepFocus();
      this.shown.set(answer);
    });
  }

  /** Tiles that were all rendered but could not be joined fail the picture, not a part. */
  protected readonly empty = computed(() => {
    const { state, failed, reason } = this.render();
    if (!this.onlyFailed()) return 'Nothing here yet.';
    if (state !== 'failed' && !failed) return 'Nothing failed.';
    return reason ? 'No single part failed; the reason is above.' : 'No single part failed.';
  });

  protected text = stateText;
  protected tone = stateTone;
  protected time = formatTime;
  protected machine = machineText;

  protected go(step: number): void {
    const next = this.page() + step;
    if (next >= 0 && next < this.pages()) this.page.set(next);
  }

  protected retry({ job, name, state }: RenderPiece): void {
    const target = { kind: 'single' as const, id: String(job), name, state, priority: this.render().priority, actions: [] };
    this.actions.run('retry', target, this.projectId()).subscribe(() => {
      this.round++;
      this.changed.emit();
    });
  }

  /** A part that failed, also while it is tried again: until that try ends, the log is the one of the failure. */
  protected hasLog(part: RenderPiece): boolean {
    return part.state === 'failed' || (!!part.attempt_note && ['waiting', 'paused', 'rendering'].includes(part.state));
  }

  /** "Final animation, frame 154". */
  protected titleOf(part: RenderPiece): string { return `${this.render().name}, ${part.name.toLowerCase()}`; }

  protected view(part: RenderPiece): void {
    const data: PictureDialogData = { title: this.titleOf(part), image: part.image!, thumbnail: part.thumbnail };
    this.dialog.open(PictureDialogComponent, { data, maxWidth: '95vw' });
  }
}
