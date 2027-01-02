// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, computed, inject, viewChild } from '@angular/core';
import { ActivatedRoute, Router } from '@angular/router';
import { MatButtonModule } from '@angular/material/button';
import { MatRadioChange, MatRadioModule } from '@angular/material/radio';
import { MatSnackBar } from '@angular/material/snack-bar';
import { AuthService } from '../../core/services/auth.service';
import { accountReturnTree } from '../../core/services/account-redirect.util';
import { RETURN_URL_PARAM } from '../../core/services/login-redirect.util';
import { ConnectedComputersComponent } from '../plugins/connected-computers.component';
import { PasswordFormComponent } from './password-form.component';
import { PhoneCodeComponent } from './phone-code.component';

/**
 * The Account page (UR-WEB-4): the own password, the own phone code and the
 * own connected computers of both kinds. While the password must change (the flag is set)
 * only the password form and Sign out are shown.
 */
@Component({
  selector: 'app-account-page',
  standalone: true,
  imports: [MatButtonModule, MatRadioModule, ConnectedComputersComponent, PasswordFormComponent, PhoneCodeComponent],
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
      <app-phone-code />
      <h2 id="new-projects">New projects</h2>
      <mat-radio-group class="start-mode" aria-labelledby="new-projects" [value]="startMode()" (change)="chooseMode($event)">
        <span>Start new projects in:</span>
        <mat-radio-button value="guided">Guided, step by step</mat-radio-button>
        <mat-radio-button value="advanced">Advanced, everything on one page</mat-radio-button>
      </mat-radio-group>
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
    .start-mode { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 16px; }
  `],
})
export class AccountPageComponent {
  private readonly auth = inject(AuthService);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);
  private readonly snackBar = inject(MatSnackBar);

  /** Follows the user live (the page reads it again after the change). */
  readonly mustChange = computed(() => this.auth.user?.must_change_password ?? false);

  protected readonly startMode = computed(() => this.auth.user?.new_project_mode ?? 'guided');

  private readonly phoneCode = viewChild(PhoneCodeComponent);

  /** Asked by the route: not while paper codes are shown that are not saved yet. */
  mayLeave(): boolean {
    return !this.phoneCode()?.holdsPage();
  }

  /** After the 204: reload the user (the flag clears), then go on to the page asked for. */
  onChanged(): void {
    const wasFlagged = this.mustChange();
    const raw = this.route.snapshot.queryParamMap.get(RETURN_URL_PARAM);
    this.phoneCode()?.load(); // the change also forgot the remembered computers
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

  protected chooseMode(change: MatRadioChange): void {
    const before = this.startMode();
    this.auth.setNewProjectMode(change.value).subscribe({
      error: () => {
        change.source.radioGroup.value = before;
        this.snackBar.open('The choice could not be saved', 'Dismiss', { duration: 5000 });
      },
    });
  }

  signOut(): void {
    const toLogin = () => void this.router.navigate(['/login']);
    this.auth.logout().subscribe({ next: toLogin, error: toLogin });
  }
}
