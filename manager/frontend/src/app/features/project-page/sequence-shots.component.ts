// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ChangeDetectionStrategy, Component, effect, inject, input, output, signal } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatSnackBar } from '@angular/material/snack-bar';
import { finalize } from 'rxjs';
import { AuthService } from '../../core/services/auth.service';
import { SequenceService, sequenceErrorText } from '../../core/services/sequence.service';
import { SequenceShot, SequenceSubmission } from '../../core/services/sequence.types';
import { SequenceDownloadsComponent } from '../projects/sequence-downloads.component';
import { PART_STATES, partTone } from './part-text.util';
import { rowFocusKeeper } from './row-focus.util';
import { ShowLogComponent } from './show-log.component';

/** The shots of a sequence: how each stands and why it failed, its downloads, and what to do with it. */
@Component({
  selector: 'app-sequence-shots',
  standalone: true,
  imports: [MatButtonModule, SequenceDownloadsComponent, ShowLogComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="table-scroll">
      <table>
        <thead><tr>
          <th scope="col">Shot</th><th scope="col">Frames</th><th scope="col">State</th><th scope="col">Downloads</th>
          <th scope="col"><span class="cdk-visually-hidden">Actions</span></th>
        </tr></thead>
        <tbody>
          @for (shot of version().shots ?? []; track shot.index) {
            <tr class="shot">
              <th scope="row" class="shot-name">{{ shot.name }}</th>
              <td class="frames">{{ shot.start_frame }} to {{ shot.end_frame - 1 }}</td>
              <td class="how">
                <span class="shot-status" [style.color]="'var(--' + tone(shot) + ')'">{{ state(shot) }}</span>
                @for (problem of problems(shot); track $index) { <div class="shot-error">{{ problem }}</div> }
              </td>
              <td class="files"><app-sequence-downloads [submissionId]="version().id" [shotIndex]="shot.index" [downloads]="shot.downloads" /></td>
              <td class="do">
                @if (shot.failed_piece !== null) {
                  <app-show-log [job]="shot.failed_piece" [name]="shot.name" [title]="version().name + ', shot ' + shot.name" />
                }
                @if (auth.canSendUnreal) {
                  @if (shot.status === 'ERROR' || shot.status === 'CANCELED') {
                    <button mat-button type="button" class="rerender" [attr.aria-label]="'Try again: ' + shot.name"
                            [attr.aria-disabled]="busy()" (click)="rerender(shot)">Try again</button>
                  }
                  <button mat-button type="button" class="new-version" [attr.aria-label]="'New version of ' + shot.name"
                          (click)="newVersion.emit(shot.name)">New version</button>
                }
              </td>
            </tr>
          }
        </tbody>
      </table>
    </div>
  `,
  styles: [`
    table { width: 100%; border-collapse: collapse; font-size: 14px; }
    th, td { padding: 6px 12px 6px 0; border-bottom: 1px solid var(--line); text-align: left; }
    thead th { color: var(--dim); font-size: 13px; }
    tbody th { font-weight: 600; min-width: 90px; overflow-wrap: anywhere; }
    .files, .frames { white-space: nowrap; }
    .shot-status { font-weight: 600; }
    .shot-error { max-width: 420px; color: var(--bad); font-size: 13px; overflow-wrap: anywhere; }
    .do { padding-right: 0; text-align: right; white-space: nowrap; }
    @media (max-width: 599.98px) {
      thead { display: none; }
      tr { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: center; gap: 2px 12px; padding: 8px 0; border-bottom: 1px solid var(--line); }
      th, td { padding: 0; border: 0; }
      .how { display: contents; }
      .frames { color: var(--dim); text-align: right; }
      .shot-status { grid-row: 2; }
      .do { grid-area: 2 / 2; }
      .shot-error, .files { grid-column: 1 / -1; }
      .files:not(:has(a)) { display: none; }
      .files app-sequence-downloads { margin-left: -12px; }
    }
  `],
})
export class SequenceShotsComponent {
  protected readonly auth = inject(AuthService);
  private readonly sequences = inject(SequenceService);
  private readonly snackBar = inject(MatSnackBar);

  readonly version = input.required<SequenceSubmission>();
  /** The name of a shot to render again as a version of its own. */
  readonly newVersion = output<string>();
  readonly changed = output<void>();

  protected readonly busy = signal(false);

  constructor() {
    const keepFocus = rowFocusKeeper('.rerender', '.new-version');
    // Runs before the rows of a new answer are shown.
    effect(() => {
      this.version();
      keepFocus();
    });
  }

  protected state({ status }: SequenceShot): string { return PART_STATES[status] ?? status; }
  protected tone({ status }: SequenceShot): string { return partTone({ status, is_paused: false }); }
  protected problems(shot: SequenceShot): string[] {
    return [shot.error_message, shot.video_error, shot.sound_error, shot.sound_video_error].filter(text => !!text);
  }

  protected rerender({ index }: SequenceShot): void {
    if (this.busy()) return;
    this.busy.set(true);
    this.sequences.rerenderShot(this.version().id, index).pipe(finalize(() => this.busy.set(false))).subscribe({
      next: () => {
        this.snackBar.open('The shot waits to be rendered again', 'Dismiss', { duration: 3000 });
        this.changed.emit();
      },
      error: (error: unknown) => {
        this.snackBar.open(sequenceErrorText(error, 'The shot could not be rendered again'), 'Dismiss', { duration: 5000 });
        this.changed.emit();
      },
    });
  }
}
