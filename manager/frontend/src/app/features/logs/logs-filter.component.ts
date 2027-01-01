// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';
import { NamedChoice, withChosen } from '../../shared/named-choice.util';
import { SearchFieldComponent } from '../../shared/search-field.component';
import { LogsView, SHOWN } from './logs-view.util';

type FieldName = 'machine' | 'show';
/** The new value of one choice; '' for its first entry. */
export interface Chosen { name: FieldName; value: string; }

interface Field { name: FieldName; label: string; options: readonly NamedChoice[]; }

/** Whose log, which lines of it, and the search field. */
@Component({
  selector: 'app-logs-filter',
  standalone: true,
  imports: [SearchFieldComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @for (field of fields(); track field.name) {
      <select class="filter-field" [attr.aria-label]="field.label" [attr.data-name]="field.name" (change)="choose(field, $event)">
        @for (option of field.options; track option.value) {
          <option [value]="option.value" [selected]="option.value === view()[field.name]">{{ option.label }}</option>
        }
      </select>
    }
    <app-search-field label="Search these lines" [search]="view().search" (searchChange)="searchChange.emit($event)" />
  `,
  styles: [`
    :host { display: flex; flex-wrap: wrap; gap: 10px; }
    app-search-field { flex: 0 1 230px; }
    select { max-width: 230px; }
    @media (max-width: 599.98px) {
      :host { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); }
      app-search-field { grid-column: 1 / -1; }
      select { width: 100%; max-width: none; }
    }
  `],
})
export class LogsFilterComponent {
  readonly view = input.required<LogsView>();
  readonly machines = input.required<readonly NamedChoice[]>();
  readonly searchChange = output<string>();
  readonly chosen = output<Chosen>();

  protected readonly fields = computed((): Field[] => [
    { name: 'machine', label: 'Log of', options: withChosen('Manager', this.machines(), this.view().machine, 'The chosen machine') },
    { name: 'show', label: 'Lines', options: SHOWN },
  ]);

  protected choose({ name }: Field, event: Event): void {
    this.chosen.emit({ name, value: (event.target as HTMLSelectElement).value });
  }
}
