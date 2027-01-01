// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ChangeDetectionStrategy, Component, computed, inject, input } from '@angular/core';
import { MatDividerModule } from '@angular/material/divider';
import { MatIconModule } from '@angular/material/icon';
import { MatMenuModule } from '@angular/material/menu';
import { RouterLink } from '@angular/router';
import { Worker } from '../../core/services/worker.service';
import { MachineActionsService } from './machine-actions.service';
import { httpUrl } from './worker-row.util';

type Action = 'rename' | 'switchOff' | 'switchOn' | 'speedTest' | 'revokeKey' | 'joinAgain' | 'remove';

/** The "..." of a machine: its own page and everything an admin does with it but rarely. */
@Component({
  selector: 'app-machine-menu',
  standalone: true,
  imports: [MatDividerModule, MatIconModule, MatMenuModule, RouterLink],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <button type="button" class="more-button" [matMenuTriggerFor]="menu" (menuClosed)="closed()"
            [attr.aria-label]="'More for ' + worker().name">
      <mat-icon aria-hidden="true">more_horiz</mat-icon>
    </button>
    <mat-menu #menu="matMenu" xPosition="before">
      @if (page(); as address) {
        <a mat-menu-item class="open-page" [href]="address" target="_blank" rel="noopener noreferrer">Open its page</a>
      }
      @if (!pending()) {
        <a mat-menu-item class="show-log" routerLink="/logs" [queryParams]="{ machine: worker().uuid }">Show its log</a>
      }
      <button mat-menu-item type="button" class="rename" [disabled]="busy()" (click)="picked = 'rename'">Rename</button>
      @if (worker().disabled) {
        <button mat-menu-item type="button" class="switch-on" [disabled]="busy()" (click)="picked = 'switchOn'">Turn on for Sethlans</button>
      } @else {
        <button mat-menu-item type="button" class="switch-off" [disabled]="busy()" (click)="picked = 'switchOff'">Turn off for Sethlans</button>
      }
      @if (worker().benchmark_display?.length) {
        <button mat-menu-item type="button" class="speed-test" [disabled]="busy()" (click)="picked = 'speedTest'">Speed test</button>
      }
      @if (worker().has_token || !pending()) { <mat-divider /> }
      @if (worker().has_token) {
        <button mat-menu-item type="button" class="revoke" [disabled]="busy()" (click)="picked = 'revokeKey'">Revoke its key</button>
        <button mat-menu-item type="button" class="join-again" [disabled]="busy()" (click)="picked = 'joinAgain'">Make it join again</button>
      }
      <!-- A machine that waits has "Refuse", which does the same. -->
      @if (!pending()) {
        <button mat-menu-item type="button" class="remove" [disabled]="busy()" (click)="picked = 'remove'">Remove</button>
      }
    </mat-menu>
  `,
})
export class MachineMenuComponent {
  private readonly actions = inject(MachineActionsService);

  readonly worker = input.required<Worker>();

  protected readonly page = computed(() => httpUrl(this.worker().ui_url));
  protected readonly pending = computed(() => this.worker().approval === 'pending');
  protected readonly busy = computed(() => this.actions.busy(this.worker()));

  /** Done once the menu has closed and given the focus back, so that a dialog can return it to the button. */
  protected picked: Action | null = null;

  protected closed(): void {
    const picked = this.picked;
    this.picked = null;
    if (picked) this.actions[picked](this.worker());
  }
}
