// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ChangeDetectionStrategy, Component, computed, inject, input } from '@angular/core';
import { MatDividerModule } from '@angular/material/divider';
import { MatIconModule } from '@angular/material/icon';
import { MatMenuModule } from '@angular/material/menu';
import { UserRow } from '../../core/services/user-admin.service';
import { UserActionsService } from './user-actions.service';

type Action =
  'makeAdmin' | 'makePerson' | 'letUseUnreal' | 'stopUnreal' | 'resetPassword' | 'turnOffPhoneCode' | 'switchOff' | 'switchOn' | 'remove';

/** The "..." of an account: everything an admin does with it. */
@Component({
  selector: 'app-user-menu',
  standalone: true,
  imports: [MatDividerModule, MatIconModule, MatMenuModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <button type="button" class="more-button" [matMenuTriggerFor]="menu" (menuClosed)="closed()"
            [attr.aria-label]="'More for ' + user().username">
      <mat-icon aria-hidden="true">more_horiz</mat-icon>
    </button>
    <mat-menu #menu="matMenu" xPosition="before">
      @if (user().role === 'admin') {
        <button mat-menu-item type="button" class="make-person" [disabled]="busy() || own()" (click)="picked = 'makePerson'">Make person</button>
      } @else {
        <button mat-menu-item type="button" class="make-admin" [disabled]="busy()" (click)="picked = 'makeAdmin'">Make admin</button>
        <!-- Admins may always use Unreal. -->
        @if (user().may_send_unreal) {
          <button mat-menu-item type="button" class="stop-unreal" [disabled]="busy()" (click)="picked = 'stopUnreal'">Stop Unreal</button>
        } @else {
          <button mat-menu-item type="button" class="let-unreal" [disabled]="busy()" (click)="picked = 'letUseUnreal'">Let use Unreal</button>
        }
      }
      <button mat-menu-item type="button" class="reset-password" [disabled]="busy() || own()" (click)="picked = 'resetPassword'">Reset password</button>
      @if (user().second_step) {
        <button mat-menu-item type="button" class="phone-code-off" [disabled]="busy() || own()" (click)="picked = 'turnOffPhoneCode'">Turn off phone code</button>
      }
      <mat-divider />
      @if (user().state === 'deactivated') {
        <button mat-menu-item type="button" class="switch-on" [disabled]="busy()" (click)="picked = 'switchOn'">Switch on account</button>
      } @else {
        <button mat-menu-item type="button" class="switch-off" [disabled]="busy() || own()" (click)="picked = 'switchOff'">Switch off account</button>
      }
      <button mat-menu-item type="button" class="delete" [disabled]="busy() || own()" (click)="picked = 'remove'">Delete</button>
      @if (own()) {
        <p class="note">Your own account: change your password and phone code on the Account page; another admin has to do the rest.</p>
      }
    </mat-menu>
  `,
  styles: [`.note { max-width: 220px; margin: 0; padding: 6px 16px 10px; color: var(--dim); font-size: 13px; }`],
})
export class UserMenuComponent {
  private readonly actions = inject(UserActionsService);

  readonly user = input.required<UserRow>();
  /** The account of the admin who looks at the page: nobody takes their own role or account away. */
  readonly own = input.required<boolean>();

  protected readonly busy = computed(() => this.actions.busy(this.user()));

  /** Done once the menu has closed and given the focus back, so that a dialog can return it to the button. */
  protected picked: Action | null = null;

  protected closed(): void {
    const picked = this.picked;
    this.picked = null;
    if (picked) this.actions[picked](this.user());
  }
}
