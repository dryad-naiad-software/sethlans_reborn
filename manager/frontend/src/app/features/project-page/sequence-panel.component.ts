// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ChangeDetectionStrategy, Component, ElementRef, computed, effect, inject, input, output, viewChild } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatSnackBar } from '@angular/material/snack-bar';
import { Observable } from 'rxjs';
import { AuthService } from '../../core/services/auth.service';
import { SequenceService, sequenceErrorText } from '../../core/services/sequence.service';
import { SEQUENCE_STATUS_LABELS, SequenceSubmission } from '../../core/services/sequence.types';
import { focusKeeper } from '../../shared/keep-focus.util';
import { MachineRowsComponent } from '../../shared/machine-rows.component';
import { canMergeSound, canRetrySound, canRetryVideo, isActive } from '../projects/sequence-actions.util';
import { SequenceDownloadsComponent } from '../projects/sequence-downloads.component';
import { SequenceShotsComponent } from './sequence-shots.component';

/**
 * What a rendered sequence has besides its frames: its video and sound with their downloads, what went wrong
 * with them, its shots, and the memory tests of its machines.
 */
@Component({
  selector: 'app-sequence-panel',
  standalone: true,
  imports: [MatButtonModule, MachineRowsComponent, SequenceDownloadsComponent, SequenceShotsComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="line" #line>
      <span class="status" #state tabindex="-1">{{ status() }}</span>
      <app-sequence-downloads [submissionId]="version().id" [downloads]="version().downloads" />
      @if (auth.canSendUnreal) {
        @if (canRetrySound(version(), version().shots)) {
          <button mat-button type="button" class="retry-sound" (click)="act(sequences.retrySound(version().id), 'The sound is made again')">Retry sound</button>
        }
        @if (canRetryVideo(version(), version().shots)) {
          <button mat-button type="button" class="retry-video" (click)="act(sequences.retryVideo(version().id), 'The video is made again')">Retry video</button>
        }
        @if (canMergeSound(version())) {
          <button mat-button type="button" class="merge-sound" (click)="act(sequences.mergeSound(version().id), 'The sound is put into the video')">Merge sound</button>
        }
      }
    </div>
    @for (problem of problems(); track $index) { <p class="problem">{{ problem }}</p> }
    @for (warning of version().warnings; track $index) { <p class="warning">{{ warning }}</p> }
    <app-sequence-shots [version]="version()" (changed)="changed.emit()" (newVersion)="newVersion.emit($event)" />
    <app-machine-rows [machines]="version().machines" />
  `,
  styles: [`
    .line { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 12px; margin-bottom: 8px; }
    .status { font-weight: 600; }
    .status:focus { outline: none; }
    .problem, .warning { margin: 0 0 8px; font-size: 13px; overflow-wrap: anywhere; }
    .problem { color: var(--bad); }
    .warning { color: var(--dim); }
  `],
})
export class SequencePanelComponent {
  protected readonly auth = inject(AuthService);
  protected readonly sequences = inject(SequenceService);
  private readonly snackBar = inject(MatSnackBar);

  /** With its shots. */
  readonly version = input.required<SequenceSubmission>();
  readonly newVersion = output<string>();
  readonly changed = output<void>();

  protected readonly canRetrySound = canRetrySound;
  protected readonly canRetryVideo = canRetryVideo;
  protected readonly canMergeSound = canMergeSound;

  protected readonly status = computed(() => {
    const version = this.version();
    const text = SEQUENCE_STATUS_LABELS[version.status] ?? version.status;
    return version.cancel_requested && isActive(version) ? `${text} (canceling)` : text;
  });
  protected readonly problems = computed(() => {
    const { error_message, video_error, sound_error, sound_video_error } = this.version();
    return [error_message, video_error, sound_error, sound_video_error].filter(text => !!text);
  });

  private readonly line = viewChild<ElementRef<HTMLElement>>('line');
  private readonly state = viewChild.required<ElementRef<HTMLElement>>('state');

  constructor() {
    const keepFocus = focusKeeper(this.state);
    // "Retry video" goes with the answer after it; runs before that is shown. The shots look after their own buttons.
    effect(() => {
      this.version();
      if (this.line()?.nativeElement.contains(document.activeElement)) keepFocus();
    });
  }

  protected act(call: Observable<unknown>, done: string): void {
    call.subscribe({
      next: () => {
        this.snackBar.open(done, 'Dismiss', { duration: 3000 });
        this.changed.emit();
      },
      error: (error: unknown) => {
        this.snackBar.open(sequenceErrorText(error, 'That did not work. Try again.'), 'Dismiss', { duration: 5000 });
        this.changed.emit();
      },
    });
  }
}
