// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, computed, inject, input, output } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { Worker } from '../../core/services/worker.service';
import { DetailsButtonComponent } from './details-button.component';
import { DetailsSectionComponent } from './details-section.component';
import { MachineActionsService } from './machine-actions.service';
import { MachineMenuComponent } from './machine-menu.component';
import { WorkerCardPatch } from './worker-row.util';

/** A machine that waits to join: its code, to compare with the one it shows itself, Accept and Refuse. */
@Component({
  selector: 'app-join-box',
  standalone: true,
  imports: [MatButtonModule, DetailsButtonComponent, DetailsSectionComponent, MachineMenuComponent],
  template: `
    <div class="box">
      <div class="main">
        <div class="about">
          <h2 class="name">New machine wants to join: {{ worker().name }}</h2>
          <p class="hint">
            @if (worker().verify_code) {
              Accept only if the same code is shown on that machine.
            } @else {
              It has no code yet. Wait until it asks again.
            }
          </p>
          <div class="from">
            It asks from <span class="enroll-ip">{{ worker().enroll_ip ?? 'an unknown address' }}</span>
            <app-details-button [worker]="worker()" [open]="open()" (pressed)="toggled.emit()" />
          </div>
        </div>
        @if (worker().verify_code) {
          <div class="code"><span class="cdk-visually-hidden">Code </span><strong class="verify-code">{{ worker().verify_code }}</strong></div>
        }
        <div class="answers">
          <!-- Kept focusable while it works, so that the keyboard does not lose its place. -->
          <button mat-stroked-button type="button" class="accept" disabledInteractive [disabled]="busy() || !worker().verify_code"
                  [attr.aria-label]="'Accept ' + worker().name" (click)="accept()">Accept</button>
          <button mat-stroked-button type="button" class="refuse" disabledInteractive [disabled]="busy()"
                  [attr.aria-label]="'Refuse ' + worker().name" (click)="refuse()">Refuse</button>
        </div>
        <app-machine-menu [worker]="worker()" />
      </div>
      <app-details-section [worker]="worker()" [open]="open()" (cardsUpdated)="cardsUpdated.emit($event)" />
    </div>
  `,
  styles: [`
    :host { display: block; }
    .box { padding: 15px 20px; border: 1px solid var(--hold); border-radius: 8px; background: var(--card); }
    .main { display: grid; grid-template-columns: minmax(0, 1fr) auto auto auto; align-items: center; gap: 10px 16px; }
    .name { margin: 0; font-size: 16px; overflow-wrap: anywhere; }
    .hint { margin: 0; color: var(--dim); font-size: 13px; }
    .from { display: flex; flex-wrap: wrap; align-items: center; column-gap: 6px; color: var(--dim); font-size: 13px; }
    .enroll-ip { overflow-wrap: anywhere; margin-right: 8px; }
    .verify-code { font: 600 19px/1.3 Consolas, 'Courier New', monospace; letter-spacing: .08em; user-select: all; }
    .answers { display: flex; gap: 14px; }
    .accept:not([aria-disabled=true]) { --mat-button-outlined-label-text-color: var(--go); }
    app-machine-menu { margin-right: -6px; }
    @container machines (max-width: 700px) {
      .box { padding: 13px 16px; }
      .main { grid-template-columns: minmax(0, 1fr) auto; align-items: start; }
      app-machine-menu { grid-row: 1; grid-column: 2; }
      .code, .answers { grid-column: 1 / -1; }
      .verify-code { font-size: 26px; }
      .answers button { flex: 1; min-height: 48px; }
    }
  `],
})
export class JoinBoxComponent {
  private readonly actions = inject(MachineActionsService);

  readonly worker = input.required<Worker>();
  readonly open = input.required<boolean>();
  readonly toggled = output<void>();
  readonly cardsUpdated = output<WorkerCardPatch>();

  protected readonly busy = computed(() => this.actions.busy(this.worker()));

  protected accept(): void { if (!this.busy()) this.actions.accept(this.worker()); }

  protected refuse(): void { if (!this.busy()) this.actions.refuse(this.worker()); }
}
