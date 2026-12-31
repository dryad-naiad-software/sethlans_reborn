// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ChangeDetectionStrategy, Component, effect, input, output, signal, untracked } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { Subject, debounceTime } from 'rxjs';

/** How long a person may pause while typing before the server is asked. */
export const TYPING_MS = 300;

/** The server takes a longer search as an error. */
export const MAX_SEARCH = 100;

/** A search field above a list; what is typed is passed on a moment later. */
@Component({
  selector: 'app-search-field',
  standalone: true,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <input type="search" class="search filter-field" [attr.aria-label]="label()" [placeholder]="label()" autocomplete="off"
           [maxLength]="maxSearch" [value]="typed()" (input)="type($event)">
  `,
  styles: [`
    :host { display: block; min-width: 0; }
    input { width: 100%; }
    input::placeholder { color: var(--dim); opacity: 1; }
  `],
})
export class SearchFieldComponent {
  readonly label = input.required<string>();
  /** What the list is searched for now. */
  readonly search = input.required<string>();
  readonly searchChange = output<string>();

  protected readonly maxSearch = MAX_SEARCH;
  /** What stands in the field; the address follows a moment later. */
  protected readonly typed = signal('');
  private readonly typing = new Subject<string>();

  constructor() {
    this.typing.pipe(debounceTime(TYPING_MS), takeUntilDestroyed()).subscribe(text => this.searchChange.emit(text.trim()));
    // Back and forward change the address without the field; a space just typed at the end stays.
    effect(() => {
      const search = this.search();
      untracked(() => { if (search !== this.typed().trim()) this.typed.set(search); });
    });
  }

  protected type(event: Event): void {
    const text = (event.target as HTMLInputElement).value;
    this.typed.set(text);
    this.typing.next(text);
  }
}
