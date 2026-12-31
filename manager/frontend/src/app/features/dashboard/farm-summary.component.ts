// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { FarmSummary } from '../../core/services/farm-summary.service';
import { aheadText } from './farm-summary.util';

/** The farm as a person sees it on Home: how busy it is and what is ahead of their work; no machine is named. */
@Component({
  selector: 'app-farm-summary',
  standalone: true,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <ul class="panel" role="list">
      <li>
        <div class="row-name machines">{{ machines() }}</div>
        <div class="row-more ahead">{{ ahead() }}</div>
      </li>
      @if (summary().queue_paused) {
        <li class="queue-paused">The whole queue is paused: no work starts until it is resumed.</li>
      }
    </ul>
  `,
  styles: [`.queue-paused { color: var(--hold); }`],
})
export class FarmSummaryComponent {
  readonly summary = input.required<FarmSummary>();

  protected readonly machines = computed(() => {
    const { machines_online: online, machines_busy: busy } = this.summary();
    if (online === 0) return 'No machine is online';
    return `${busy} of ${online} ${online === 1 ? 'machine' : 'machines'} busy`;
  });
  protected readonly ahead = computed(() => aheadText(this.summary()));
}
