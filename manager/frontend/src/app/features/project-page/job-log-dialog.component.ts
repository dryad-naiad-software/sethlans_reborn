// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Clipboard } from '@angular/cdk/clipboard';
import {
  ChangeDetectionStrategy, Component, ElementRef, afterRenderEffect, computed, inject, signal, viewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatButtonModule } from '@angular/material/button';
import { MAT_DIALOG_DATA, MatDialogModule } from '@angular/material/dialog';
import { JobLastOutput, JobService } from '../../core/services/job.service';

export interface JobLogDialogData {
  job: number;
  /** "Final animation, frame 154". */
  title: string;
}

/** The name of the file for a title: only what every system takes. */
export function logFileName(title: string): string {
  return `${title.replace(/[^\p{L}\p{N}._-]+/gu, '-').replace(/^[-.]+|[-.]+$/g, '').slice(0, 80) || 'render'}-log.txt`;
}

/** What the last try of a job wrote, opened at its end, where the error usually is. Always plain text. */
@Component({
  selector: 'app-job-log-dialog',
  standalone: true,
  imports: [MatButtonModule, MatDialogModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <h2 mat-dialog-title>Log of {{ data.title }}</h2>
    <mat-dialog-content>
      @if (unread()) {
        <p class="state" role="alert">The log could not be read. Close this and try again.</p>
      } @else if (log(); as log) {
        <p class="about" role="status">{{ about() }}</p>
        @if (log.text) {
          <pre #lines tabindex="0" role="region" aria-label="Log">{{ log.text }}</pre>
        }
      } @else {
        <p class="state" role="status">Loading...</p>
      }
    </mat-dialog-content>
    <mat-dialog-actions align="end">
      @if (log()?.text) {
        <button mat-button type="button" class="copy" (click)="copy()">Copy</button>
        <button mat-button type="button" class="download" (click)="download()">Download</button>
        <span class="said" role="status">{{ said() }}</span>
      }
      <button mat-stroked-button mat-dialog-close type="button">Close</button>
    </mat-dialog-actions>
  `,
  styles: [`
    mat-dialog-content { display: flex; flex-direction: column; }
    .about { margin: 0 0 10px; overflow-wrap: anywhere; }
    pre {
      flex: 1 1 auto; min-height: 96px; max-height: 60vh; margin: 0; padding: 10px 12px; overflow: auto;
      border: 1px solid var(--line); border-radius: 6px; background: var(--page); color: var(--ink);
      font: 12.5px/1.5 Consolas, Menlo, 'DejaVu Sans Mono', monospace; white-space: pre-wrap; overflow-wrap: anywhere;
    }
    pre:focus-visible { outline-offset: -2px; }
    .said { flex: 1; color: var(--dim); font-size: 13px; }
    @media (max-width: 599.98px) { .said { order: -1; flex-basis: 100%; } .said:empty { display: none; } }
  `],
})
export class JobLogDialogComponent {
  protected readonly data = inject<JobLogDialogData>(MAT_DIALOG_DATA);
  private readonly clipboard = inject(Clipboard);

  protected readonly log = signal<JobLastOutput | null>(null);
  protected readonly unread = signal(false);
  protected readonly said = signal('');
  private readonly lines = viewChild<ElementRef<HTMLElement>>('lines');

  constructor() {
    inject(JobService).lastOutput(this.data.job).pipe(takeUntilDestroyed())
      .subscribe({ next: answer => this.log.set(answer), error: () => this.unread.set(true) });
    afterRenderEffect(() => {
      const lines = this.lines()?.nativeElement;
      if (lines) lines.scrollTop = lines.scrollHeight;
    });
  }

  /** What the text is and where it comes from, or why there is none. */
  protected readonly about = computed(() => {
    const { renderer, machine, attempt, cut, text } = this.log()!;
    const unreal = renderer === 'UNREAL';
    const full = `The full log of Unreal is only on the machine${machine ? ` ${machine}` : ''}.`;
    if (!text) {
      return `Nothing is stored for this render. It may have been started again meanwhile${
        unreal ? `. ${full}` : "; else the worker's own log on the machine may say more."}`;
    }
    const from = [machine && ` from ${machine}`, attempt && `, try ${attempt}`].filter(Boolean).join('');
    const what = `${unreal ? 'Summary of the render' : "Blender's output"}${from}${cut ? ', only its end' : ''}.`;
    return unreal ? `${what} ${full}` : what;
  });

  /** For Copy and Download: a line on top says what it belongs to. */
  private readonly file = computed(() => `${this.data.title}\n${this.about()}\n\n${this.log()!.text}`);

  protected copy(): void {
    this.said.set(this.clipboard.copy(this.file()) ? 'Copied.' : 'Could not copy; select the text and copy it by hand.');
  }

  protected download(): void {
    const address = URL.createObjectURL(new Blob([this.file()], { type: 'text/plain;charset=utf-8' }));
    const link = document.createElement('a');
    link.href = address;
    link.download = logFileName(this.data.title);
    link.click();
    // Some browsers start reading only after the click has returned.
    setTimeout(() => URL.revokeObjectURL(address), 1000);
  }
}
