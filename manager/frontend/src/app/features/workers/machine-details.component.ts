// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { DatePipe } from '@angular/common';
import { Component, computed, input, output } from '@angular/core';
import { Worker } from '../../core/services/worker.service';
import { WorkerBenchmarksComponent } from './worker-benchmarks.component';
import { WorkerCardsComponent } from './worker-cards.component';
import { cardsOf, validTime } from './worker-cards.util';
import { WorkerCardPatch, httpUrl, unrealText } from './worker-row.util';
import { WorkerVersionComponent } from './worker-version.component';

/** Everything the page knows of a machine and its card does not show at a glance. */
@Component({
  selector: 'app-machine-details',
  standalone: true,
  imports: [DatePipe, WorkerBenchmarksComponent, WorkerCardsComponent, WorkerVersionComponent],
  template: `
    <dl class="about">
      <div><dt>Host name</dt><dd class="hostname">{{ worker().hostname || 'not known' }}</dd></div>
      <div><dt>Address</dt><dd class="address">{{ worker().ip_address || 'not known' }}</dd></div>
      <div><dt>System</dt><dd class="system">{{ worker().os || 'not known' }}</dd></div>
      <div><dt>Processor</dt><dd class="processor">{{ worker().cpu_name || 'not known' }}</dd></div>
      @if (otherCard()) {
        <div><dt>Graphics card</dt><dd class="other-card">{{ otherCard() }}</dd></div>
      }
      <div><dt>Sethlans</dt><dd><app-worker-version [worker]="worker()" /></dd></div>
      @if (unreal()) { <div><dt>Unreal</dt><dd class="unreal-system">{{ unreal() }}</dd></div> }
      <div><dt>Last sign of life</dt><dd class="last-seen">{{ (seen() | date:'medium') ?? 'none yet' }}</dd></div>
      <div>
        <dt>Its own page</dt>
        <dd class="own-page">
          @if (page(); as address) {
            <a [href]="address" target="_blank" rel="noopener noreferrer">{{ address }}</a>
          } @else { not known }
        </dd>
      </div>
      @if (worker().set_up_with_manager) {
        <div><dt>Set up</dt><dd class="set-up-note">with the manager</dd></div>
      }
    </dl>
    <app-worker-benchmarks [worker]="worker()" />
    <app-worker-cards [worker]="worker()" (cardsUpdated)="cardsUpdated.emit($event)" />
  `,
  styles: [`
    :host { display: block; }
    .about { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 230px), 1fr)); gap: 10px 20px; margin: 0; }
    dt { color: var(--dim); font-size: 13px; }
    dd { margin: 0; overflow-wrap: anywhere; }
  `],
})
export class MachineDetailsComponent {
  readonly worker = input.required<Worker>();
  /** The answer of an action on its cards, for the page to apply to the row at once. */
  readonly cardsUpdated = output<WorkerCardPatch>();

  protected readonly page = computed(() => httpUrl(this.worker().ui_url));
  protected readonly unreal = computed(() => unrealText(this.worker().unreal_capabilities));
  protected readonly seen = computed(() => validTime(this.worker().last_heartbeat));
  /** The card the machine named without a report of its cards. */
  protected readonly otherCard = computed(() => cardsOf(this.worker().card_status).length ? '' : this.worker().gpu_name);
}
