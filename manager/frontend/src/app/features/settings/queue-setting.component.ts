// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, DestroyRef, OnInit, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import { QueueSettingService } from '../../core/services/queue-setting.service';
import { SaveState } from './save-state';
import { SettingRowComponent } from './setting-row.component';

/** Whether the farm takes new work: the pause of the whole queue. */
@Component({
  selector: 'app-queue-setting',
  standalone: true,
  imports: [MatSlideToggleModule, SettingRowComponent],
  template: `
    <app-setting-row key="queue" title="Take new work" [state]="state" [unread]="unread()" (again)="load()"
                     text="Off pauses the whole farm: each machine finishes the piece it is on, everything else waits.">
      @if (on() === false) { <p more class="paused">Paused. New renders wait until you turn this on again.</p> }
      @if (on() !== null) {
        <mat-slide-toggle class="queue-switch" hideIcon aria-labelledby="queue-title" aria-describedby="queue-text"
                          disabledInteractive [checked]="on()!" [disabled]="state.saving()" (change)="turn($event.checked)" />
      }
    </app-setting-row>
  `,
  styles: [`.paused { margin: 0; color: var(--hold); font-size: 13px; }`],
})
export class QueueSettingComponent implements OnInit {
  private readonly service = inject(QueueSettingService);
  private readonly destroyRef = inject(DestroyRef);

  protected readonly state = new SaveState();
  /** Null until it is known. */
  protected readonly on = signal<boolean | null>(null);
  protected readonly unread = signal(false);

  ngOnInit(): void { this.load(); }

  protected load(): void {
    this.service.getStatus().pipe(takeUntilDestroyed(this.destroyRef)).subscribe({
      next: status => { this.unread.set(false); this.on.set(!status.queue_paused); },
      error: () => this.unread.set(true),
    });
  }

  protected turn(on: boolean): void {
    this.on.set(on);
    (on ? this.service.resume() : this.service.pause()).pipe(this.state.follow()).subscribe({
      next: status => this.on.set(!status.queue_paused),
      error: () => this.on.set(!on),
    });
  }
}
