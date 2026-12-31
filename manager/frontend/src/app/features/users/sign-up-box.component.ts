// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ChangeDetectionStrategy, Component, computed, inject, input } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { UserRow } from '../../core/services/user-admin.service';
import { dayAndTime } from '../../shared/time-text.util';
import { UserActionsService } from './user-actions.service';

/** Somebody who signed up and waits for an admin: Accept or Refuse. */
@Component({
  selector: 'app-sign-up-box',
  standalone: true,
  imports: [MatButtonModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="asks-box">
      <div class="about">
        <h2 class="name">{{ user().username }} asks for an account</h2>
        <p class="hint">
          @if (user().email) { <span class="email">{{ user().email }}</span>, }
          signed up {{ signedUp() }}
        </p>
      </div>
      <div class="answers">
        <!-- Kept focusable while it works, so that the keyboard does not lose its place. -->
        <button mat-stroked-button type="button" class="accept" disabledInteractive [disabled]="busy()"
                [attr.aria-label]="'Accept ' + user().username" (click)="accept()">Accept</button>
        <button mat-stroked-button type="button" class="refuse" disabledInteractive [disabled]="busy()"
                [attr.aria-label]="'Refuse ' + user().username" (click)="refuse()">Refuse</button>
      </div>
    </div>
  `,
  styles: [`
    :host { display: block; }
    .asks-box { display: flex; align-items: center; justify-content: space-between; gap: 10px 16px; }
    .about { min-width: 0; }
    .name { margin: 0; font-size: 16px; overflow-wrap: anywhere; }
    .hint { margin: 0; color: var(--dim); font-size: 13px; overflow-wrap: anywhere; }
    .answers { display: flex; flex: none; gap: 14px; }
    @container people (max-width: 700px) {
      .asks-box { flex-direction: column; align-items: stretch; }
      .answers button { flex: 1; min-height: 48px; }
    }
  `],
})
export class SignUpBoxComponent {
  private readonly actions = inject(UserActionsService);

  readonly user = input.required<UserRow>();

  protected readonly busy = computed(() => this.actions.busy(this.user()));
  protected readonly signedUp = computed(() => dayAndTime(this.user().created_at));

  protected accept(): void { if (!this.busy()) this.actions.accept(this.user()); }

  protected refuse(): void { if (!this.busy()) this.actions.refuse(this.user()); }
}
