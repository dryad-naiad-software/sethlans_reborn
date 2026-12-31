// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, input, output } from '@angular/core';

export interface Choice<T> {
  value: T;
  title: string;
  /** One plain sentence; a line break is kept. */
  detail: string;
  disabled?: boolean;
}

let groups = 0;

/** One of a few, each a card with a name and a sentence about it. */
@Component({
  selector: 'app-choice-cards',
  standalone: true,
  template: `
    <fieldset [disabled]="disabled()">
      <legend class="cdk-visually-hidden">{{ legend() }}</legend>
      @for (choice of choices(); track $index) {
        <label class="choice" [class.chosen]="choice.value === value()" [class.off]="disabled() || choice.disabled">
          <input type="radio" [name]="group" [checked]="choice.value === value()" [disabled]="!!choice.disabled"
            (change)="chosen.emit(choice.value)" />
          <strong>{{ choice.title }}</strong><span>{{ choice.detail }}</span>
        </label>
      }
    </fieldset>
  `,
  styles: [`
    fieldset { display: flex; flex-wrap: wrap; gap: 14px; margin: 0 0 16px; padding: 0; border: 0; min-width: 0; }
    .choice {
      flex: 1 1 180px; min-width: 0; padding: 14px; position: relative; box-sizing: border-box;
      border: 1px solid var(--edge); border-radius: 8px; cursor: pointer; overflow-wrap: anywhere;
    }
    .choice span { display: block; color: var(--dim); font-size: 14px; white-space: pre-line; }
    .chosen { border-color: var(--run); box-shadow: 0 0 0 1px var(--run); }
    .off { cursor: default; color: var(--dim); }
    .choice:has(:focus-visible) { outline: 2px solid var(--run); outline-offset: 3px; }
    .choice input { position: absolute; opacity: 0; width: 1px; height: 1px; }
  `],
})
export class ChoiceCardsComponent<T> {
  /** What is chosen here, for a screen reader. */
  readonly legend = input.required<string>();
  readonly choices = input.required<Choice<T>[]>();
  readonly value = input.required<T | null>();
  readonly disabled = input(false);
  readonly chosen = output<T>();

  protected readonly group = `choice-cards-${++groups}`;
}
