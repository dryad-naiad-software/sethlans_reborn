// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';
import { SearchFieldComponent } from '../../shared/search-field.component';
import { ListView, STATE_FILTERS, StateFilter } from './project-list-query.util';

/** The search field and the choice of a state above the projects. */
@Component({
  selector: 'app-project-filter',
  standalone: true,
  imports: [SearchFieldComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <app-search-field label="Search projects" [search]="view().search" (searchChange)="searchChange.emit($event)" />
    <select class="state filter-field" aria-label="State" (change)="choose($event)">
      @for (filter of filters; track filter.value) {
        <option [value]="filter.value" [selected]="filter.value === view().state">{{ filter.label }}</option>
      }
    </select>
  `,
  styles: [`
    :host { display: flex; gap: 10px; min-width: 0; }
    app-search-field { flex: 1 1 210px; }
    .state { flex: 0 1 auto; }
  `],
})
export class ProjectFilterComponent {
  readonly view = input.required<ListView>();
  readonly searchChange = output<string>();
  readonly stateChange = output<StateFilter>();

  protected readonly filters = STATE_FILTERS;

  protected choose(event: Event): void {
    this.stateChange.emit((event.target as HTMLSelectElement).value as StateFilter);
  }
}
