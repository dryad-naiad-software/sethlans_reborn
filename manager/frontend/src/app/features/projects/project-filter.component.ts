// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ChangeDetectionStrategy, Component, effect, input, output, signal, untracked } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { Subject, debounceTime } from 'rxjs';
import { ListView, MAX_SEARCH, STATE_FILTERS, StateFilter } from './project-list-query.util';

/** How long a person may pause while typing before the server is asked. */
export const TYPING_MS = 300;

/** The search field and the choice of a state above the projects. */
@Component({
  selector: 'app-project-filter',
  standalone: true,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <input type="search" class="search" aria-label="Search projects" placeholder="Search projects" autocomplete="off"
           [maxLength]="maxSearch" [value]="typed()" (input)="type($event)">
    <select class="state" aria-label="State" (change)="choose($event)">
      @for (filter of filters; track filter.value) {
        <option [value]="filter.value" [selected]="filter.value === view().state">{{ filter.label }}</option>
      }
    </select>
  `,
  styles: [`
    :host { display: flex; gap: 10px; min-width: 0; }
    input, select {
      box-sizing: border-box; height: 38px; min-width: 0; padding: 0 12px; border: 1px solid var(--edge);
      border-radius: 6px; background: var(--card); color: var(--ink); font: inherit;
    }
    input::placeholder { color: var(--dim); opacity: 1; }
    .search { flex: 1 1 210px; }
    .state { flex: 0 1 auto; padding: 0 8px; }
    @media (max-width: 599.98px) { input, select { height: 44px; font-size: 16px; } }
  `],
})
export class ProjectFilterComponent {
  readonly view = input.required<ListView>();
  readonly searchChange = output<string>();
  readonly stateChange = output<StateFilter>();

  protected readonly filters = STATE_FILTERS;
  protected readonly maxSearch = MAX_SEARCH;
  /** What stands in the field; the address follows a moment later. */
  protected readonly typed = signal('');
  private readonly typing = new Subject<string>();

  constructor() {
    this.typing.pipe(debounceTime(TYPING_MS), takeUntilDestroyed()).subscribe(text => this.searchChange.emit(text.trim()));
    // Back and forward change the address without the field; a space just typed at the end stays.
    effect(() => {
      const search = this.view().search;
      untracked(() => { if (search !== this.typed().trim()) this.typed.set(search); });
    });
  }

  protected type(event: Event): void {
    const text = (event.target as HTMLInputElement).value;
    this.typed.set(text);
    this.typing.next(text);
  }

  protected choose(event: Event): void {
    this.stateChange.emit((event.target as HTMLSelectElement).value as StateFilter);
  }
}
