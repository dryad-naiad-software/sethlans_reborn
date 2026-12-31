// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { Worker } from '../../core/services/worker.service';
import { benchmarkLine } from './worker-benchmarks.util';

/** The speed test results of a machine, one line per card or processor; "Speed test" in the menu runs it again. */
@Component({
  selector: 'app-worker-benchmarks',
  standalone: true,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (lines().length) {
      <h3>Speed test</h3>
      <ul class="benchmark-lines" role="list">
        @for (line of lines(); track $index) { <li>{{ line }}</li> }
      </ul>
    }
  `,
  styles: [`
    h3 { margin: 16px 0 4px; font-size: 15px; }
    ul { margin: 0; padding: 0; list-style: none; }
    li { overflow-wrap: anywhere; }
  `],
})
export class WorkerBenchmarksComponent {
  readonly worker = input.required<Worker>();

  protected readonly lines = computed(() => (this.worker().benchmark_display ?? []).map(benchmarkLine));
}
