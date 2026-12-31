// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { RouterLink } from '@angular/router';
import { MachineLine } from './machine-lines.util';

/** So many machines fit beside the renders; the rest is on the Machines page. */
export const SHOWN_MACHINES = 8;

/** The admins' machines on Home: name, cards, state and what each renders. */
@Component({
  selector: 'app-machines-panel',
  standalone: true,
  imports: [RouterLink],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <ul class="panel" role="list">
      @for (machine of shown(); track machine.uuid) {
        <li>
          <div>
            <div class="row-name">{{ machine.name }}</div>
            <div class="row-more">{{ machine.cards }}</div>
          </div>
          <div>
            <div class="row-name state" [style.color]="'var(--' + machine.tone + ')'">{{ machine.state }}</div>
            <div class="row-more">{{ machine.detail }}</div>
          </div>
        </li>
      }
      @if (machines().length > shown().length) {
        <li><a routerLink="/workers">All {{ machines().length }} machines</a></li>
      }
    </ul>
  `,
  styles: [`li { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 12px; }`],
})
export class MachinesPanelComponent {
  readonly machines = input.required<MachineLine[]>();
  protected readonly shown = computed(() => this.machines().slice(0, SHOWN_MACHINES));
}
