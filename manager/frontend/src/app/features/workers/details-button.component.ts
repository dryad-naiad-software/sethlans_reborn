// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';
import { MatIconModule } from '@angular/material/icon';
import { Worker } from '../../core/services/worker.service';

/** Opens and closes the details of a machine. */
@Component({
  selector: 'app-details-button',
  standalone: true,
  imports: [MatIconModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <button type="button" class="details-button" [attr.aria-expanded]="open()" [attr.aria-controls]="'details-' + worker().uuid"
            [attr.aria-label]="'Details of ' + worker().name" (click)="pressed.emit()">
      Details<mat-icon aria-hidden="true">{{ open() ? 'expand_less' : 'expand_more' }}</mat-icon>
    </button>
  `,
  styles: [`
    button {
      display: inline-flex; align-items: center; padding: 2px 2px 2px 6px; margin-left: -6px; border: 0; border-radius: 6px;
      background: none; color: var(--dim); font: inherit; font-size: 13px; cursor: pointer;
    }
    button:hover { background: var(--track); color: var(--ink); }
    mat-icon { width: 18px; height: 18px; font-size: 18px; }
    @media (pointer: coarse) { button { min-height: 44px; padding-inline: 10px 6px; margin-left: -10px; } }
  `],
})
export class DetailsButtonComponent {
  readonly worker = input.required<Worker>();
  readonly open = input.required<boolean>();
  readonly pressed = output<void>();
}
