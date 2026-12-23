// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, computed, inject, input, output, signal } from '@angular/core';
import { Observable, defer, filter, finalize, switchMap } from 'rxjs';
import { MatButtonModule } from '@angular/material/button';
import { MatCheckboxChange, MatCheckboxModule } from '@angular/material/checkbox';
import { MatDialog } from '@angular/material/dialog';
import { MatSnackBar } from '@angular/material/snack-bar';
import { AuthService } from '../../core/services/auth.service';
import { isForbidden, refusalText } from '../../core/services/refusal-text.util';
import { ChangeUserBody, UserAdminService, UserRow } from '../../core/services/user-admin.service';
import { ConfirmDialogComponent, ConfirmDialogData } from '../../shared/confirm-dialog.component';
import { ResetPasswordDialogComponent } from './reset-password-dialog.component';

/** The projects line of the delete question (UR-MG-5: they move to the deleting admin). */
export function moveText(count: number): string {
  if (count === 0) {
    return 'They have no projects.';
  }
  return `${count} ${count === 1 ? 'project moves' : 'projects move'} to you.`;
}

/**
 * The buttons of one account row (UR-WEB-5): approve and reject a sign-up; role, Unreal tick,
 * deactivate, reset password and delete otherwise. A refusal's own `detail` goes out as `failed`.
 */
@Component({
  selector: 'app-user-row-actions',
  standalone: true,
  imports: [MatButtonModule, MatCheckboxModule],
  template: `
    @if (row().state === 'pending') {
      <button mat-stroked-button type="button" class="approve-btn" [disabled]="busy()" (click)="approve()">Approve</button>
      <button mat-stroked-button type="button" class="reject-btn" [disabled]="busy()" (click)="reject()">Reject</button>
    } @else {
      <mat-checkbox class="unreal-box" [checked]="row().role === 'admin' || row().may_send_unreal"
                    [disabled]="busy() || row().role === 'admin'"
                    (change)="changeUnreal($event)">Unreal</mat-checkbox>
      <button mat-stroked-button type="button" class="role-btn" [disabled]="busy() || own()"
              (click)="change({ is_admin: row().role !== 'admin' })">
        {{ row().role === 'admin' ? 'Make user' : 'Make admin' }}
      </button>
      <button mat-stroked-button type="button" class="active-btn" [disabled]="busy() || (own() && row().state === 'active')"
              (click)="change({ is_active: row().state === 'deactivated' })">
        {{ row().state === 'deactivated' ? 'Activate' : 'Deactivate' }}
      </button>
      <button mat-stroked-button type="button" class="reset-btn" [disabled]="busy()" (click)="reset()">Reset password</button>
      <button mat-stroked-button color="warn" type="button" class="delete-btn" [disabled]="busy() || own()"
              (click)="remove()">Delete</button>
    }
  `,
  styles: [`
    :host { display: flex; flex-wrap: wrap; align-items: center; gap: 4px; }
  `],
})
export class UserRowActionsComponent {
  private readonly users = inject(UserAdminService);
  private readonly dialog = inject(MatDialog);
  private readonly snackBar = inject(MatSnackBar);
  private readonly auth = inject(AuthService);

  readonly row = input.required<UserRow>();
  /** The changed row (approve, change, reset). */
  readonly updated = output<UserRow>();
  /** The id of a row that is gone (reject, delete). */
  readonly removed = output<number>();
  /** The plain sentence of a refusal; a 403 is left out, the interceptor shows it. */
  readonly failed = output<string>();

  /** True while a request of this row runs: its buttons wait. */
  readonly busy = signal(false);

  /** You cannot demote, deactivate or delete yourself (the server refuses with 409 as well). */
  readonly own = computed(() => this.row().username === this.auth.user?.username);

  approve(): void {
    this.run(this.users.approve(this.row().id), row => this.updated.emit(row));
  }

  reject(): void {
    this.confirm({
      title: 'Reject sign-up',
      message: `Reject and delete the sign-up of "${this.row().username}"?`,
      confirmText: 'Reject',
    }).pipe(switchMap(() => this.track(this.users.reject(this.row().id))))
      .subscribe(this.observer(() => this.removed.emit(this.row().id)));
  }

  change(body: ChangeUserBody): void {
    this.run(this.users.change(this.row().id, body), row => this.updated.emit(row));
  }

  /** The tick changes the Unreal right; if the server says no, the box goes back to the row. */
  changeUnreal(event: MatCheckboxChange): void {
    const row = this.row();
    this.track(this.users.change(row.id, { may_send_unreal: event.checked })).subscribe({
      next: changed => this.updated.emit(changed),
      error: (err: unknown) => {
        event.source.checked = row.role === 'admin' || row.may_send_unreal;
        this.observer<UserRow>(() => undefined).error(err);
      },
    });
  }

  reset(): void {
    this.dialog.open(ResetPasswordDialogComponent, { data: this.row() }).afterClosed()
      .pipe(filter((row): row is UserRow => !!row))
      .subscribe(row => {
        this.updated.emit(row);
        this.snackBar.open(`${row.username} must choose a new password at the next sign-in.`, 'Dismiss', { duration: 5000 });
      });
  }

  remove(): void {
    const { id, username, project_count } = this.row();
    this.confirm({
      title: 'Delete account',
      message: `Delete "${username}"? ${moveText(project_count)}`,
      confirmText: 'Delete',
    }).pipe(switchMap(() => this.track(this.users.remove(id))))
      .subscribe(this.observer(result => {
        this.removed.emit(id);
        this.snackBar.open(`Deleted ${username}. ${moveText(result.moved_projects)}`, 'Dismiss', { duration: 5000 });
      }));
  }

  private confirm(data: ConfirmDialogData): Observable<boolean> {
    return this.dialog.open(ConfirmDialogComponent, { data }).afterClosed().pipe(filter(yes => yes === true));
  }

  private run<T>(call: Observable<T>, done: (value: T) => void): void {
    this.track(call).subscribe(this.observer(done));
  }

  private track<T>(call: Observable<T>): Observable<T> {
    return defer(() => {
      this.busy.set(true);
      return call.pipe(finalize(() => this.busy.set(false)));
    });
  }

  private observer<T>(done: (value: T) => void) {
    return {
      next: done,
      error: (err: unknown) => {
        if (!isForbidden(err)) {
          this.failed.emit(refusalText(err, 'The change could not be made.'));
        }
      },
    };
  }
}
