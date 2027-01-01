// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ChangeDetectionStrategy, Component, ElementRef, computed, input, output, signal, viewChild } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';

/** The field of a setting that is typed: a changed text shows its own Save. */
@Component({
  selector: 'app-setting-field',
  standalone: true,
  imports: [MatButtonModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <form class="field" [class.long]="!unit()" (submit)="$event.preventDefault(); submit()">
      <span class="box">
        <input #box type="text" autocomplete="off" spellcheck="false" [id]="key() + '-field'" [value]="shown()"
               [attr.inputmode]="unit() ? 'numeric' : null"
               [attr.aria-labelledby]="key() + '-title'" [attr.aria-describedby]="key() + '-text ' + key() + '-wrong'"
               [attr.aria-invalid]="wrong() ? true : null" (input)="draft.set(box.value)" />
        @if (unit()) { <span class="unit" aria-hidden="true">{{ unit() }}</span> }
      </span>
      @if (changed()) {
        <button mat-stroked-button type="submit" class="save" disabledInteractive [disabled]="busy() || !!wrong()">Save</button>
      }
      <span class="wrong" role="alert" [id]="key() + '-wrong'">{{ wrong() }}</span>
    </form>
  `,
  styles: [`
    :host { min-width: 0; }
    .field { display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: 8px 12px; }
    .box {
      display: flex; align-items: center; box-sizing: border-box; max-width: 100%; height: 36px; padding: 0 12px;
      border: 1px solid var(--edge); border-radius: 6px; background: var(--page);
    }
    .box:focus-within { outline: 2px solid var(--run); outline-offset: 1px; }
    .box:has([aria-invalid]) { border-color: var(--bad); }
    input { min-width: 0; max-width: 100%; padding: 0; border: 0; background: none; color: var(--ink); font: inherit; }
    .field:not(.long) input { width: 62px; text-align: right; }
    .long { justify-content: flex-start; }
    .long .box { flex: 1; }
    .long input { width: 100%; }
    :host input:focus-visible { outline: none; }
    .unit { margin-left: 6px; color: var(--dim); }
    .wrong { flex-basis: 100%; color: var(--bad); font-size: 13px; }
    .wrong:empty { display: none; }
    @media (max-width: 599.98px) { .field { justify-content: flex-start; } }
    @media (pointer: coarse) { .box, .save { height: 44px; } }
  `],
})
export class SettingFieldComponent {
  private readonly box = viewChild.required<ElementRef<HTMLInputElement>>('box');

  readonly key = input.required<string>();
  /** The text as it is saved. */
  readonly value = input.required<string>();
  /** What the number counts; without it the field is for a long text. */
  readonly unit = input('');
  readonly busy = input(false);
  /** Says what is wrong with a text, '' when nothing is. */
  readonly check = input<(text: string) => string>(() => '');
  readonly save = output<string>();

  /** Null while nothing was typed. It stays when saving failed. */
  protected readonly draft = signal<string | null>(null);
  protected readonly shown = computed(() => this.draft() ?? this.value());
  protected readonly changed = computed(() => this.shown().trim() !== this.value());
  protected readonly wrong = computed(() => this.changed() ? this.check()(this.shown().trim()) : '');

  /** The text `sent` was saved: the field shows the saved one again, unless something else was typed meanwhile. */
  done(sent: string): void {
    if (this.draft()?.trim() === sent) this.draft.set(null);
  }

  protected submit(): void {
    if (!this.changed() || this.wrong() || this.busy()) return;
    // "Save" goes away once it has done its work.
    this.box().nativeElement.focus();
    this.save.emit(this.shown().trim());
  }
}
