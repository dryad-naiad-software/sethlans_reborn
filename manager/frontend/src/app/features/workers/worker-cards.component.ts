// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, EventEmitter, Input, Output } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { Worker } from '../../core/services/worker.service';
import { CardAlert, CardEntry, CardNotice, CardStatus } from '../../core/services/worker-cards.model';
import { WorkerCardAlertsComponent } from './worker-card-alerts.component';
import { WorkerCardChoiceStatusComponent } from './worker-card-choice-status.component';
import { WorkerCardPatch } from './worker-row.util';
import {
  addressLabel, alertsOf, cardName, cardsOf, hasCardStatus, heldText, noticeText, screenLabels,
  stateLabel, stateTone,
} from './worker-cards.util';

/**
 * The read-only graphics card panel of one worker, shown in its expanded
 * row (FR-CF-3). Every text from the worker goes in through interpolation;
 * the only link is the worker UI address the list already validated.
 */
@Component({
  selector: 'app-worker-cards',
  standalone: true,
  imports: [MatButtonModule, MatIconModule, WorkerCardAlertsComponent, WorkerCardChoiceStatusComponent],
  template: `
    <section class="cards-panel" aria-label="Graphics cards">
      @if (status; as s) {
        @if (s.problem) {
          <p class="problem">{{ s.problem }}</p>
        }
        @if (s.rebuild_waiting) {
          <p class="rebuild-waiting">
            Waiting for running GPU jobs to finish before using the new card list.
          </p>
        }
        <app-worker-card-alerts
          [workerUuid]="worker.uuid"
          [alerts]="alerts"
          [dismissals]="worker.card_alert_dismissals"
          (dismissed)="cardsUpdated.emit($event)" />
        @for (warning of s.warnings ?? []; track $index) {
          <p class="warning">
            <mat-icon aria-hidden="true">warning</mat-icon>
            <span>{{ warning.text }}</span>
          </p>
        }
        @if (cards.length > 0) {
          <div class="table-scroll">
          <table class="cards">
            <thead>
              <tr>
                <th>Card</th><th>Address</th><th>Ticked</th><th>State</th><th>Screen</th><th>Job</th><th>Note</th>
              </tr>
            </thead>
            <tbody>
              @for (card of cards; track card.key) {
                <tr class="card">
                  <td class="card-name">{{ name(card) }}</td>
                  <td class="card-address">{{ address(card) }}</td>
                  <td class="card-ticked">{{ card.ticked ? 'Yes' : 'No' }}</td>
                  <td class="card-state" [class]="'tone-' + tone(card)">
                    {{ state(card) }}
                  </td>
                  <td class="card-screen">
                    @for (label of screen(card); track label) {
                      <span class="screen-mark">{{ label }}</span>@if (!$last) {<span class="sep">, </span>}
                    }
                  </td>
                  <td class="card-job">{{ held(card) }}</td>
                  <td class="card-note">{{ card.note }}</td>
                </tr>
              }
            </tbody>
          </table>
          </div>
        } @else {
          <p class="no-cards">This worker reported no graphics cards.</p>
        }
        @for (notice of s.notices ?? []; track $index) {
          <p class="notice">{{ noticeLine(notice) }}</p>
        }
      }
      <!-- Also says when the cards are not reported yet (FR-CF-7). -->
      <app-worker-card-choice-status [worker]="worker" (choiceUpdated)="cardsUpdated.emit($event)" />
      @if (uiUrl) {
        <a mat-stroked-button class="worker-ui-link" [href]="uiUrl"
           target="_blank" rel="noopener noreferrer">
          <mat-icon>open_in_new</mat-icon>
          Open the worker's page
        </a>
      }
    </section>
  `,
  styles: [`
    .cards-panel { padding: 8px 16px 16px; }
    .problem { color: var(--bad); font-weight: 600; }
    .rebuild-waiting { color: var(--dim); font-style: italic; }
    .warning {
      display: flex; align-items: center; gap: 8px;
      color: var(--hold); border: 1px solid; padding: 4px 8px; border-radius: 4px;
    }
    .notice { color: var(--run); }
    .cards { border-collapse: collapse; margin: 8px 0; }
    .cards th, .cards td { text-align: left; padding: 4px 12px 4px 0; }
    .tone-good { color: var(--go); }
    .tone-bad { color: var(--bad); }
    .tone-amber { color: var(--hold); }
    .card-note { color: var(--dim); }
    .screen-mark { margin-right: 8px; white-space: nowrap; }
    .sep { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
    .no-cards { color: var(--dim); }
  `],
})
export class WorkerCardsComponent {
  @Input({ required: true }) worker!: Worker;
  /** The worker UI address, already limited to http(s) by the list; never built from card text. */
  @Input() uiUrl: string | null = null;
  /** A card action's answer (Dismiss 200, Send 202, Withdraw 204), for the list to apply to the row. */
  @Output() cardsUpdated = new EventEmitter<WorkerCardPatch>();

  /** The report when it is usable (`schema === 1`), else `null` (`null` and `{}` alike). */
  get status(): CardStatus | null {
    return hasCardStatus(this.worker.card_status) ? this.worker.card_status : null;
  }

  get cards(): CardEntry[] { return cardsOf(this.worker.card_status); }

  get alerts(): CardAlert[] { return alertsOf(this.worker.card_status); }

  name(card: CardEntry): string { return cardName(card); }

  address(card: CardEntry): string { return addressLabel(card.key); }

  state(card: CardEntry): string { return stateLabel(card.state); }

  tone(card: CardEntry): string { return stateTone(card.state); }

  screen(card: CardEntry): string[] { return screenLabels(card); }

  /** FR-PC-MGR-4: the job holding the card, empty when free. */
  held(card: CardEntry): string { return heldText(card) ?? ''; }

  noticeLine(notice: CardNotice): string { return noticeText(notice); }
}
