// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, input, output } from '@angular/core';
import { MatIconModule } from '@angular/material/icon';
import { STEP_TITLES, StepId } from './render-form.summary';

const ICONS: Record<StepId, string> = {
  scene: 'description', what: 'movie', quality: 'tune', video: 'videocam', check: 'check',
};

/** The steps as a row of icons; a step that is done can be chosen. */
@Component({
  selector: 'app-step-list',
  standalone: true,
  imports: [MatIconModule],
  template: `
    <ol class="steps" aria-label="Steps">
      @for (step of steps(); track step; let i = $index) {
        <li [class.current]="step === current()" [class.done]="isDone(i)">
          <button type="button" [disabled]="step === current() || i > reached()"
            [attr.aria-current]="step === current() ? 'step' : null" (click)="chosen.emit(step)">
            <span class="round"><mat-icon aria-hidden="true">{{ isDone(i) ? 'check' : icon(step) }}</mat-icon></span>
            <span class="title">{{ title(step) }}</span>
            @if (isDone(i)) { <span class="cdk-visually-hidden">, done</span> }
          </button>
        </li>
      }
    </ol>
  `,
  styles: [`
    .steps { display: flex; margin: 0 0 18px; padding: 0; list-style: none; }
    li { flex: 1 1 0; min-width: 0; position: relative; text-align: center; }
    li + li::before { content: ''; position: absolute; top: 23px; left: calc(-50% + 28px); right: calc(50% + 28px); height: 2px; background: var(--line); }
    button { display: flex; flex-direction: column; align-items: center; gap: 6px; width: 100%; padding: 0;
      border: 0; background: none; color: var(--dim); font: inherit; font-size: 13px; cursor: pointer; }
    button:disabled { cursor: default; }
    .round { display: flex; align-items: center; justify-content: center; width: 48px; height: 48px;
      border: 2px solid var(--line); border-radius: 50%; background: var(--card); box-sizing: border-box; }
    .done .round { border-color: var(--go); color: var(--go); }
    .done button { color: var(--go); }
    .current .round { border-color: var(--run); color: var(--run); }
    .current button { color: var(--run); font-weight: 600; }
    @media (max-width: 599.98px) {
      .round { width: 40px; height: 40px; }
      li + li::before { top: 19px; left: calc(-50% + 22px); right: calc(50% + 22px); }
      button { font-size: 11px; }
    }
  `],
})
export class StepListComponent {
  readonly steps = input.required<StepId[]>();
  readonly current = input.required<StepId>();
  /** The furthest step that may be chosen: one that was passed or shown, with no mistake before it. */
  readonly reached = input.required<number>();
  readonly chosen = output<StepId>();

  protected icon(step: StepId): string { return ICONS[step]; }
  protected title(step: StepId): string { return STEP_TITLES[step]; }
  protected isDone(index: number): boolean {
    return index <= this.reached() && this.steps()[index] !== this.current() && index < this.steps().length - 1;
  }
}
