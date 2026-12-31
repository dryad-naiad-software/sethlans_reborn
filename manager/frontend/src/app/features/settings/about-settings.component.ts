// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, inject, signal } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { MatButtonModule } from '@angular/material/button';
import { MatDialog } from '@angular/material/dialog';
import { RouterLink } from '@angular/router';
import { ManagerVersionService } from '../../core/services/manager-version.service';
import { ShutdownService } from '../../core/services/shutdown.service';
import { asked } from '../../shared/ask.util';
import { SaveState } from './save-state';
import { SettingRowComponent } from './setting-row.component';

/** This manager itself: its version, its system status, and turning it off. */
@Component({
  selector: 'app-about-settings',
  standalone: true,
  imports: [RouterLink, MatButtonModule, SettingRowComponent],
  template: `
    <div class="panel settings">
      <app-setting-row key="version" title="Version" text="Of the manager, the part that hands out the work.">
        <span class="version">{{ version() || 'unknown' }}</span>
      </app-setting-row>
      <app-setting-row key="system-status" title="System status" text="The parts the manager needs, such as FFmpeg for videos.">
        <a mat-stroked-button routerLink="/admin/system-status" class="system-status"
           aria-labelledby="open-status system-status-title"><span id="open-status">Open</span></a>
      </app-setting-row>
      <app-setting-row key="shut-down" title="Shut down"
                       text="Stops the manager. An installed Sethlans, or one in Docker, starts again by itself after a few seconds.">
        <p more class="stopping" role="status">
          @if (stopping()) { Sethlans is shutting down. Reload this page once it runs again. }
        </p>
        <p more class="refused" role="alert">{{ state.failed() }}</p>
        <button mat-stroked-button type="button" class="shut-down mat-warn" disabledInteractive aria-describedby="shut-down-text"
                [disabled]="stopping() || state.saving()" (click)="shutDown()">Shut down</button>
      </app-setting-row>
    </div>
  `,
  styles: [`
    .version { font-variant-numeric: tabular-nums; }
    .stopping, .refused { margin: 0; font-size: 13px; }
    .stopping { color: var(--hold); }
    .refused { color: var(--bad); }
  `],
})
export class AboutSettingsComponent {
  private readonly service = inject(ShutdownService);
  private readonly dialog = inject(MatDialog);

  protected readonly version = toSignal(inject(ManagerVersionService).version());
  protected readonly state = new SaveState();
  protected readonly stopping = signal(false);

  protected shutDown(): void {
    if (this.stopping() || this.state.saving()) return;
    asked(this.dialog, {
      title: 'Shut down Sethlans?', confirmText: 'Shut down',
      message: 'This page stops working for everybody. The machines keep running and wait, but a picture that is finished '
        + 'meanwhile may have to be rendered again. An installed Sethlans, or one in Docker, starts again by itself after a '
        + 'few seconds; to stop it for good, stop it on its computer. One started by hand has to be started again there.',
    }).subscribe(() => {
      this.service.shutdown().pipe(this.state.follow()).subscribe({
        next: () => this.stopping.set(true),
        error: () => undefined, // the row says why
      });
    });
  }
}
