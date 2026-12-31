// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ChangeDetectionStrategy, Component, computed, inject, input, output, signal } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatMenuModule } from '@angular/material/menu';
import { finalize } from 'rxjs';
import { RenderAction } from '../../core/services/project-renders.service';
import { RenderActionsService, RenderTarget } from './render-actions.service';
import { actionText, splitActions } from './render-text.util';

/** The usual next steps of a render as buttons, and everything else it offers behind "...". */
@Component({
  selector: 'app-render-buttons',
  standalone: true,
  imports: [MatButtonModule, MatIconModule, MatMenuModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <!-- By place: Pause turns into Resume in the same button, which keeps the focus. -->
    @for (action of parts().main; track $index) {
      <button mat-stroked-button type="button" class="step" [class.pause]="action === 'pause'" [attr.data-action]="action"
              [attr.aria-disabled]="busy()" [attr.aria-label]="full() ? null : text(action) + ': ' + render().name"
              (click)="run(action)">{{ text(action) }}</button>
    }
    @if (parts().more.length || extraText()) {
      <button type="button" class="more-button" [matMenuTriggerFor]="menu" (menuClosed)="closed()"
              [attr.aria-label]="'More for ' + render().name">
        <mat-icon aria-hidden="true">more_horiz</mat-icon>
      </button>
    }
    <mat-menu #menu="matMenu" xPosition="before">
      @if (extraText(); as entry) {
        <button mat-menu-item type="button" class="extra" (click)="picked = 'extra'">{{ entry }}</button>
      }
      @for (action of parts().more; track action) {
        <button mat-menu-item type="button" [attr.data-action]="action" [disabled]="busy()" (click)="picked = action">
          {{ text(action) }}
        </button>
      }
    </mat-menu>
  `,
  styles: [`
    :host { display: flex; align-items: center; gap: 8px; }
    .pause { --mat-button-outlined-label-text-color: var(--hold); }
    [aria-disabled='true'] { opacity: .6; }
  `],
})
export class RenderButtonsComponent {
  private readonly actions = inject(RenderActionsService);

  readonly render = input.required<RenderTarget>();
  readonly projectId = input.required<string>();
  /** So many buttons beside the menu. */
  readonly buttons = input(1);
  readonly projectPaused = input(false);
  /** The name of the render stands right above, so the buttons need not repeat it. */
  readonly full = input(false);
  /** One more entry of the menu, which the page itself does; '' for none. */
  readonly extraText = input('');
  /** Something was done; the page reads its list again. */
  readonly changed = output<void>();
  readonly extra = output<void>();

  protected readonly busy = signal(false);
  protected readonly parts = computed(() => splitActions(this.render(), this.buttons(), this.projectPaused()));

  /** Done once the menu has closed and given the focus back, so that a dialog can return it to the button. */
  protected picked: RenderAction | 'extra' | null = null;

  protected closed(): void {
    const picked = this.picked;
    this.picked = null;
    if (picked === 'extra') this.extra.emit();
    else if (picked) this.run(picked);
  }

  protected text(action: RenderAction): string { return actionText(action, this.render()); }

  protected run(action: RenderAction): void {
    if (this.busy()) return;
    this.busy.set(true);
    this.actions.run(action, this.render(), this.projectId()).pipe(finalize(() => this.busy.set(false)))
      .subscribe(() => this.changed.emit());
  }
}
