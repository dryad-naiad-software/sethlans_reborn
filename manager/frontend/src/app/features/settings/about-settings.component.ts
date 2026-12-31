// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, DestroyRef, OnInit, computed, inject, signal } from '@angular/core';
import { takeUntilDestroyed, toSignal } from '@angular/core/rxjs-interop';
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
      <app-setting-row key="shut-down" title="Shut down" [text]="shutDownText()" [unread]="unread()" (again)="load()">
        @if (canShutDown() === false) {
          <p more class="docker">Sethlans runs in Docker. To stop it, run <code>docker compose stop</code> on the manager's
            computer, in the folder of its compose file.</p>
        }
        <p more class="stopping" role="status">
          @if (stopping()) { Sethlans is shutting down. Start it again on its computer, then reload this page. }
        </p>
        <p more class="refused" role="alert">{{ state.failed() }}</p>
        @if (canShutDown()) {
          <button mat-stroked-button type="button" class="shut-down mat-warn" disabledInteractive aria-describedby="shut-down-text"
                  [disabled]="stopping() || state.saving()" (click)="shutDown()">Shut down</button>
        }
      </app-setting-row>
    </div>
  `,
  styles: [`
    .version { font-variant-numeric: tabular-nums; }
    .docker, .stopping, .refused { margin: 0; font-size: 13px; }
    .stopping { color: var(--hold); }
    .refused { color: var(--bad); }
  `],
})
export class AboutSettingsComponent implements OnInit {
  private readonly service = inject(ShutdownService);
  private readonly dialog = inject(MatDialog);
  private readonly destroyRef = inject(DestroyRef);

  protected readonly version = toSignal(inject(ManagerVersionService).version());
  protected readonly state = new SaveState();
  protected readonly stopping = signal(false);
  /** False in Docker, which would start Sethlans again; null until it is known. */
  protected readonly canShutDown = signal<boolean | null>(null);
  protected readonly unread = signal(false);
  protected readonly shutDownText = computed(() => this.canShutDown() === false
    ? '' : "Stops Sethlans on the manager's computer until somebody starts it again there, or logs in if it starts at login.");

  ngOnInit(): void { this.load(); }

  protected load(): void {
    this.service.info().pipe(takeUntilDestroyed(this.destroyRef)).subscribe({
      next: info => { this.unread.set(false); this.canShutDown.set(info.available); },
      error: () => this.unread.set(true),
    });
  }

  protected shutDown(): void {
    if (this.stopping() || this.state.saving()) return;
    asked(this.dialog, {
      title: 'Shut down Sethlans?', confirmText: 'Shut down',
      message: "This page stops working for everybody. Whatever the manager's computer renders itself is rendered again later. "
        + 'The other machines keep running and wait; a picture they finish meanwhile may have to be rendered again. '
        + "To go on, somebody has to start Sethlans again on the manager's computer, or log in there "
        + 'if it starts at login.',
    }).subscribe(() => {
      this.service.shutdown().pipe(this.state.follow()).subscribe({
        next: () => this.stopping.set(true),
        error: () => undefined, // the row says why
      });
    });
  }
}
