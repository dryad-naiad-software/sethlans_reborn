// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ChangeDetectionStrategy, Component, ElementRef, effect, input, output, untracked, viewChild } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { focusKeeper } from '../../shared/keep-focus.util';
import { SaveState } from './save-state';

/**
 * One setting: its name, a sentence about it, its control at the right, and what became of the last change.
 * The control names itself by `<key>-title` and `<key>-text`. Content marked `more` stands under the sentence.
 */
@Component({
  selector: 'app-setting-row',
  standalone: true,
  imports: [MatButtonModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="row" [class.wide]="wide()" [class.typed]="typed()">
      <div class="about">
        <h3 #name class="title" tabindex="-1" [id]="key() + '-title'">{{ title() }}</h3>
        <p class="text" [id]="key() + '-text'">{{ text() }}</p>
        <ng-content select="[more]" />
        <p class="problem" role="alert">
          @if (unread()) {
            This could not be read. <button mat-button type="button" class="again" (click)="again.emit()">Try again</button>
          } @else { {{ state()?.failed() }} }
        </p>
      </div>
      <div class="control">
        <span class="saved" role="status">{{ state()?.saved() ? 'Saved' : '' }}</span>
        @if (!unread()) { <ng-content /> }
      </div>
    </div>
  `,
  styles: [`
    :host { display: block; }
    .row { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: center; gap: 8px 20px; }
    .title { margin: 0; outline: none; }
    .text { margin: 0; color: var(--dim); font-size: 13px; }
    .problem { margin: 0; color: var(--bad); font-size: 13px; overflow-wrap: anywhere; }
    .control { display: flex; align-items: center; justify-content: flex-end; gap: 14px; min-width: 0; }
    .saved { color: var(--go); font-size: 13px; }
    .wide { grid-template-columns: minmax(0, 1fr); }
    .wide .control { justify-content: flex-start; }
    .wide .saved { order: 1; }
    @media (max-width: 599.98px) {
      .typed { grid-template-columns: minmax(0, 1fr); }
      .typed .control { justify-content: flex-start; }
      .typed .saved { order: 1; }
    }
  `],
})
export class SettingRowComponent {
  /** Names the elements of the row. */
  readonly key = input.required<string>();
  readonly title = input.required<string>();
  readonly text = input('');
  readonly state = input<SaveState>();
  /** The control needs the whole width: it stands under the text. */
  readonly wide = input(false);
  /** The control is a field: it grows while somebody types, so a phone shows it under the text. */
  readonly typed = input(false);
  /** The setting could not be read, so there is nothing to change yet. */
  readonly unread = input(false);
  readonly again = output<void>();

  private readonly name = viewChild.required<ElementRef<HTMLElement>>('name');
  private readonly keepFocus = focusKeeper(this.name);

  constructor() {
    // Runs before the row is drawn anew: "Try again" may have the focus and goes once the setting is read.
    effect(() => { if (!this.unread()) untracked(() => this.keepFocus()); });
  }
}
