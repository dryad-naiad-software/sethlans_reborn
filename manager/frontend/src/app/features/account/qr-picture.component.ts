// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

/** The light border every QR picture needs, in squares. */
const BORDER = 4;
const SQUARE_PX = 4;

interface Bar {
  x: number;
  y: number;
  width: number;
}

/** The dark squares as bars, one for each run in a row; a bar leaves no hair lines between its squares. */
export function darkBars(rows: readonly string[]): Bar[] {
  return rows.flatMap((row, y) =>
    Array.from(row.matchAll(/1+/g), run => ({ x: run.index + BORDER, y: y + BORDER, width: run[0].length })));
}

/** The picture an authenticator app scans, from rows of 0 and 1. Dark on white in the dark look too, or phones cannot read it. */
@Component({
  selector: 'app-qr-picture',
  standalone: true,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <svg role="img" aria-label="Picture to scan with an authenticator app. The key beside it does the same."
         [attr.viewBox]="'0 0 ' + size() + ' ' + size()" [attr.width]="size() * squarePx" [attr.height]="size() * squarePx"
         shape-rendering="crispEdges">
      <rect class="paper" [attr.width]="size()" [attr.height]="size()" />
      @for (bar of bars(); track $index) {
        <rect class="ink" [attr.x]="bar.x" [attr.y]="bar.y" [attr.width]="bar.width" height="1" />
      }
    </svg>
  `,
  styles: [`
    :host { display: block; }
    svg { display: block; max-width: 100%; height: auto; border: 1px solid var(--line); border-radius: 4px; forced-color-adjust: none; }
    .paper { fill: var(--qr-paper); }
    .ink { fill: var(--qr-ink); }
  `],
})
export class QrPictureComponent {
  readonly rows = input.required<readonly string[]>();

  protected readonly squarePx = SQUARE_PX;
  protected readonly size = computed(() => this.rows().length + 2 * BORDER);
  protected readonly bars = computed(() => darkBars(this.rows()));
}
