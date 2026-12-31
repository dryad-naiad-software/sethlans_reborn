// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';
import { SearchFieldComponent } from '../../shared/search-field.component';
import { HistoryView, PERIODS, RESULTS } from './history-query.util';

export interface NamedChoice { value: string; label: string; }

type FieldName = Exclude<keyof HistoryView, 'search'>;
/** The new value of one choice; '' for all. */
export interface Chosen { name: FieldName; value: string; }

interface Field { name: FieldName; label: string; options: readonly NamedChoice[]; }

/** The chosen one stays a choice while the names are read, and when it is not among them. */
function withChosen(all: string, names: readonly NamedChoice[], chosen: string, unknown: string): NamedChoice[] {
  const missing = chosen && !names.some(({ value }) => value === chosen) ? [{ value: chosen, label: unknown }] : [];
  return [{ value: '', label: all }, ...missing, ...names];
}

/** The search field and the four choices above the history. */
@Component({
  selector: 'app-history-filter',
  standalone: true,
  imports: [SearchFieldComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <app-search-field label="Search" [search]="view().search" (searchChange)="searchChange.emit($event)" />
    @for (field of fields(); track field.name) {
      <select class="filter-field" [attr.aria-label]="field.label" [attr.data-name]="field.name" (change)="choose(field, $event)">
        @for (option of field.options; track option.value) {
          <option [value]="option.value" [selected]="option.value === view()[field.name]">{{ option.label }}</option>
        }
      </select>
    }
  `,
  styles: [`
    :host { display: flex; flex-wrap: wrap; gap: 10px; }
    app-search-field { flex: 0 1 230px; }
    select { max-width: 210px; }
    @media (max-width: 599.98px) {
      :host { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); }
      app-search-field { grid-column: 1 / -1; }
      select { width: 100%; max-width: none; }
    }
  `],
})
export class HistoryFilterComponent {
  readonly view = input.required<HistoryView>();
  readonly projects = input.required<readonly NamedChoice[]>();
  readonly machines = input.required<readonly NamedChoice[]>();
  readonly searchChange = output<string>();
  readonly chosen = output<Chosen>();

  protected readonly fields = computed((): Field[] => {
    const { project, machine } = this.view();
    return [
      { name: 'project', label: 'Project', options: withChosen('All projects', this.projects(), project, 'The chosen project') },
      { name: 'machine', label: 'Machine', options: withChosen('All machines', this.machines(), machine, 'The chosen machine') },
      { name: 'result', label: 'Result', options: RESULTS },
      { name: 'period', label: 'Period', options: PERIODS },
    ];
  });

  protected choose({ name }: Field, event: Event): void {
    this.chosen.emit({ name, value: (event.target as HTMLSelectElement).value });
  }
}
