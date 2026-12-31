// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, computed, input, output, viewChild } from '@angular/core';
import { MatIconModule } from '@angular/material/icon';
import { Worker } from '../../core/services/worker.service';
import { DetailsButtonComponent } from './details-button.component';
import { DetailsSectionComponent } from './details-section.component';
import { DeviceRowComponent } from './device-row.component';
import { deviceRows } from './machine-devices.util';
import { MachineMenuComponent } from './machine-menu.component';
import { machineNotes } from './machine-notes.util';
import { WorkerCardPatch, systemName } from './worker-row.util';
import { machineState } from './worker-status.util';

/** A machine: its state, what each of its cards does, and what needs a look. */
@Component({
  selector: 'app-machine-card',
  standalone: true,
  imports: [MatIconModule, DetailsButtonComponent, DetailsSectionComponent, DeviceRowComponent, MachineMenuComponent],
  template: `
    <div class="card" [class.offline]="worker().status === 'OFFLINE'">
      <div class="main">
        <div class="about">
          <h2 class="name">{{ worker().name }}</h2>
          @if (system()) { <div class="facts">{{ system() }}</div> }
          <div class="how">
            <span class="state" [style.color]="'var(--' + state().tone + ')'">{{ state().text }}</span>
            <app-details-button [worker]="worker()" [open]="open()" (pressed)="toggled.emit()" />
          </div>
        </div>
        <ul class="devices" role="list" [attr.aria-label]="'What ' + worker().name + ' renders with'">
          @for (row of rows(); track row.key) { <li><app-device-row [row]="row" /></li> }
        </ul>
        <app-machine-menu [worker]="worker()" />
      </div>
      @if (!open() && notes().length) {
        <ul class="notes" role="list">
          @for (note of notes(); track note.kind) {
            <li>
              <button type="button" class="note" [class]="note.kind" [style.color]="'var(--' + note.tone + ')'" (click)="openDetails()">
                <mat-icon aria-hidden="true">{{ note.kind === 'choice' ? 'schedule' : 'warning' }}</mat-icon>
                <span>{{ note.text }}</span>
              </button>
            </li>
          }
        </ul>
      }
      <app-details-section [worker]="worker()" [open]="open()" (cardsUpdated)="cardsUpdated.emit($event)" />
    </div>
  `,
  styles: [`
    :host { display: block; }
    .card { padding: 13px 20px; border: 1px solid var(--line); border-radius: 8px; background: var(--card); }
    .main { display: grid; grid-template-columns: minmax(0, 288px) minmax(0, 1fr) auto; align-items: center; gap: 12px 20px; }
    .name { margin: 0; font-size: 16px; overflow-wrap: anywhere; }
    .facts { color: var(--dim); font-size: 13px; }
    .how { display: flex; flex-wrap: wrap; align-items: center; column-gap: 14px; }
    .state { font-weight: 600; }
    .devices, .notes { margin: 0; padding: 0; list-style: none; }
    .devices { display: grid; gap: 10px; }
    .offline .name, .offline .devices { color: var(--dim); }
    app-machine-menu { margin-right: -6px; }
    .notes { margin-top: 10px; }
    .note {
      display: flex; align-items: center; gap: 6px; padding: 3px 0; border: 0; background: none; font: inherit; font-size: 14px;
      text-align: left; overflow-wrap: anywhere; cursor: pointer;
    }
    .note:hover span { text-decoration: underline; }
    .note mat-icon { flex: none; width: 18px; height: 18px; font-size: 18px; }
    @media (pointer: coarse) { .note { min-height: 44px; } }
    @container machines (max-width: 860px) {
      .card { padding: 13px 16px; }
      .main { grid-template-columns: minmax(0, 1fr) auto; align-items: start; }
      .devices { grid-row: 2; grid-column: 1 / -1; gap: 14px; }
      app-machine-menu { grid-row: 1; grid-column: 2; }
    }
  `],
})
export class MachineCardComponent {
  readonly worker = input.required<Worker>();
  readonly open = input.required<boolean>();
  readonly toggled = output<void>();
  readonly cardsUpdated = output<WorkerCardPatch>();

  private readonly details = viewChild.required(DetailsSectionComponent);
  protected readonly system = computed(() => systemName(this.worker().os));
  protected readonly state = computed(() => machineState(this.worker()));
  protected readonly rows = computed(() => deviceRows(this.worker()));
  protected readonly notes = computed(() => machineNotes(this.worker()));

  protected openDetails(): void {
    this.toggled.emit();
    this.details().focusWhenOpen();
  }
}
