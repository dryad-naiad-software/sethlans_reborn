// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import {
  ChangeDetectionStrategy, Component, DestroyRef, ElementRef, afterNextRender, afterRenderEffect, computed, inject, input,
  viewChild,
} from '@angular/core';
import { LogLine } from '../../core/services/log.types';
import { levelWord, lineTime } from './logs-view.util';

/** Rounding of the browser, and a last line that is almost in view. */
const NEAR_END_PX = 24;

/** The lines of a log, always as plain text. It stays at the end while its reader is there. */
@Component({
  selector: 'app-log-lines',
  standalone: true,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div #box class="box" tabindex="0" role="region" aria-label="Log" (scroll)="atEnd = nearEnd()">
      @if (rows().length) {
        <ul role="list">
          @for (row of rows(); track $index) {
            <li [class]="row.tone"><span class="when">{{ row.time }}</span>&ngsp;<span class="level">{{ row.word }}</span>&ngsp;<span class="text">{{ row.text }}</span></li>
          }
        </ul>
      } @else {
        <p>{{ nothing() }}</p>
      }
    </div>
  `,
  styles: [`
    :host { display: block; }
    .box {
      box-sizing: border-box; height: max(260px, 100dvh - 250px); padding: 8px 0; overflow: auto; overflow-anchor: none;
      border: 1px solid var(--line); border-radius: 8px; background: var(--card);
      font: 12.5px/1.5 Consolas, Menlo, 'DejaVu Sans Mono', monospace;
    }
    .box:focus-visible { outline-offset: -2px; }
    ul { margin: 0; padding: 0; list-style: none; }
    /* Inline, so that a copied line stays one line. */
    li { padding: 1px 14px 1px calc(11px + 27ch); border-left: 3px solid transparent; text-indent: -27ch; }
    .when, .level { display: inline-block; text-indent: 0; color: var(--dim); }
    .when { width: 16ch; }
    .level { width: 9ch; }
    .text { white-space: pre-wrap; overflow-wrap: anywhere; }
    .warning { border-left-color: var(--hold); }
    .warning .level { color: var(--hold); font-weight: 600; }
    .error, .critical { border-left-color: var(--bad); }
    .error .level, .critical .level { color: var(--bad); font-weight: 600; }
    p { margin: 0; padding: 40px 16px; color: var(--dim); font: 15px/1.45 'Source Sans 3', 'Segoe UI', sans-serif; text-align: center; }
    @media (max-width: 599.98px) {
      li { padding: 4px 10px 4px 9px; text-indent: 0; }
      .when, .level { width: auto; }
      .text { display: block; }
    }
  `],
})
export class LogLinesComponent {
  readonly lines = input.required<readonly LogLine[]>();
  /** What to say when there is no line. */
  readonly nothing = input.required<string>();

  private readonly box = viewChild.required<ElementRef<HTMLElement>>('box');
  protected atEnd = true;
  /** Worked out once for each list, not again with every scroll. */
  protected readonly rows = computed(() => this.lines().map(({ at, level, text }) =>
    ({ time: lineTime(at), word: levelWord(level), tone: level?.toLowerCase() ?? '', text })));

  constructor() {
    const destroyRef = inject(DestroyRef);
    afterRenderEffect(() => {
      this.rows();
      this.stayAtEnd();
    });
    // Another width breaks the lines elsewhere.
    afterNextRender(() => {
      const watch = new ResizeObserver(() => this.stayAtEnd());
      watch.observe(this.box().nativeElement);
      destroyRef.onDestroy(() => watch.disconnect());
    });
  }

  /** Nobody reads further up or has text selected, so that newer lines disturb nobody. */
  canFollow(): boolean {
    const selection = getSelection();
    const selected = !!selection && !selection.isCollapsed && selection.containsNode(this.box().nativeElement, true);
    return this.atEnd && !selected;
  }

  /** With the next lines the end is shown, wherever the reader was. */
  goToEnd(): void {
    this.atEnd = true;
    this.stayAtEnd();
  }

  focus(): void { this.box().nativeElement.focus({ preventScroll: true }); }

  protected nearEnd(): boolean {
    const { scrollHeight, scrollTop, clientHeight } = this.box().nativeElement;
    return scrollHeight - scrollTop - clientHeight < NEAR_END_PX;
  }

  private stayAtEnd(): void {
    const box = this.box().nativeElement;
    if (this.atEnd) box.scrollTop = box.scrollHeight;
  }
}
