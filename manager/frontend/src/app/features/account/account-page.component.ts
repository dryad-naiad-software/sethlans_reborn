// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, computed, inject } from '@angular/core';
import { ActivatedRoute, Router } from '@angular/router';
import { MatButtonModule } from '@angular/material/button';
import { MatSnackBar } from '@angular/material/snack-bar';
import { AuthService } from '../../core/services/auth.service';
import { accountReturnTree } from '../../core/services/account-redirect.util';
import { RETURN_URL_PARAM } from '../../core/services/login-redirect.util';
import { ConnectedComputersComponent } from '../plugins/connected-computers.component';
import { PasswordFormComponent } from './password-form.component';

/**
 * The Account page (UR-WEB-4): the own password and the own connected
 * computers of both kinds. While the password must change (the flag is set)
 * only the password form and Sign out are shown.
 */
@Component({
  selector: 'app-account-page',
  standalone: true,
  imports: [MatButtonModule, ConnectedComputersComponent, PasswordFormComponent],
  template: `
    <h1>Account</h1>
    @if (mustChange()) {
      <p class="notice">You must choose a new password before you continue.</p>
    }
    <h2>Change password</h2>
    <div class="panel padded password"><app-password-form (changed)="onChanged()" /></div>
    @if (mustChange()) {
      <button mat-button type="button" class="signout-btn" (click)="signOut()">Sign out</button>
    } @else {
      <h2>Connected computers: Blender</h2>
      <app-connected-computers [clientKind]="'blender'" [ownOnly]="true" />
      <h2>Connected computers: Unreal</h2>
      <app-connected-computers [clientKind]="'unreal'" [ownOnly]="true" />
    }
  `,
  styles: [`
    .notice { font-weight: 600; }
    .password { max-width: 402px; box-sizing: border-box; }
    .signout-btn { margin-top: 16px; }
  `],
})
export class AccountPageComponent {
  private readonly auth = inject(AuthService);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);
  private readonly snackBar = inject(MatSnackBar);

  /** Follows the user live (the page reads it again after the change). */
  readonly mustChange = computed(() => this.auth.user?.must_change_password ?? false);

  /** After the 204: reload the user (the flag clears), then go on to the page asked for. */
  onChanged(): void {
    const wasFlagged = this.mustChange();
    const raw = this.route.snapshot.queryParamMap.get(RETURN_URL_PARAM);
    this.auth.getCurrentUser().subscribe({
      next: () => {
        if (wasFlagged || raw) {
          void this.router.navigateByUrl(accountReturnTree(this.router, raw));
        } else {
          this.snackBar.open('Password changed', 'Dismiss', { duration: 3000 });
        }
      },
      error: () => this.snackBar.open('Password changed. Reload the page.', 'Dismiss', { duration: 5000 }),
    });
  }

  signOut(): void {
    const toLogin = () => void this.router.navigate(['/login']);
    this.auth.logout().subscribe({ next: toLogin, error: toLogin });
  }
}
