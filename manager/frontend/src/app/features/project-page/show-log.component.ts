// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ChangeDetectionStrategy, Component, ElementRef, inject, input } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatDialog } from '@angular/material/dialog';
import { AuthService } from '../../core/services/auth.service';
import { JobLogDialogComponent, JobLogDialogData } from './job-log-dialog.component';

/** "Show log" at something that failed. Only for admins: a log tells about machines. */
@Component({
  selector: 'app-show-log',
  standalone: true,
  imports: [MatButtonModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (auth.isAdmin) {
      <button mat-button type="button" class="show-log" [attr.aria-label]="'Show log: ' + name()" (click)="open()">Show log</button>
    }
  `,
})
export class ShowLogComponent {
  protected readonly auth = inject(AuthService);
  private readonly dialog = inject(MatDialog);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;

  readonly job = input.required<number>();
  /** What failed, for the name of the button: "Frame 12". */
  readonly name = input.required<string>();
  /** For the heading of the log: "Final animation, frame 12". */
  readonly title = input.required<string>();

  protected open(): void {
    const data: JobLogDialogData = { job: this.job(), title: this.title() };
    // The button may be gone when the log is closed: somebody started the part again meanwhile.
    const around = this.host.closest('app-render-parts, app-sequence-shots, app-render-facts');
    this.dialog.open(JobLogDialogComponent, { data, width: '900px', maxWidth: '95vw', autoFocus: 'first-heading' })
      .afterClosed().subscribe(() => {
        if (document.activeElement !== document.body) return;
        around?.querySelector<HTMLElement>('.only-failed input, .new-version, h2')?.focus();
      });
  }
}
