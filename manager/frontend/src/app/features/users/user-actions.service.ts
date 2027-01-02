// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { HttpErrorResponse } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { MatDialog } from '@angular/material/dialog';
import { MatSnackBar } from '@angular/material/snack-bar';
import { Observable, Subject, catchError, filter, map, of, tap } from 'rxjs';
import { isForbidden, refusalText } from '../../core/services/refusal-text.util';
import { ChangeUserBody, UserAdminService, UserRow } from '../../core/services/user-admin.service';
import { asked } from '../../shared/ask.util';
import { ConfirmDialogData } from '../../shared/confirm-dialog.component';
import { Running } from '../../shared/running';
import { ResetPasswordDialogComponent } from './reset-password-dialog.component';
import { UserCreateDialogComponent } from './user-create-dialog.component';
import { moveText } from './user-text.util';

/** What an action did to the list: a new or changed row, a row that went, or something only the server's list tells. */
export type UserChange = { row: UserRow } | { gone: number } | { reload: true };

const REFUSED = 'The change was refused. The list was read again.';

/**
 * What an admin does with an account: asks before it takes something away, calls the server, says why it refused.
 * The page provides it and listens to `changes`.
 */
@Injectable()
export class UserActionsService {
  private readonly users = inject(UserAdminService);
  private readonly dialog = inject(MatDialog);
  private readonly snackBar = inject(MatSnackBar);
  private readonly running = new Running<number>();

  readonly changes = new Subject<UserChange>();

  busy(user: UserRow): boolean { return this.running.has(user.id); }

  add(): void {
    this.dialog.open<UserCreateDialogComponent, unknown, UserRow>(UserCreateDialogComponent).afterClosed().pipe(
      filter((row): row is UserRow => !!row),
    ).subscribe(row => this.changes.next({ row }));
  }

  accept(user: UserRow): void {
    this.run(user, this.users.approve(user.id).pipe(map(row => ({ row }))));
  }

  refuse(user: UserRow): void {
    this.ask(user, {
      title: 'Refuse account', confirmText: 'Refuse',
      message: `Refuse ${user.username}? The sign-up is deleted. To get an account later they have to sign up again.`,
    }, () => this.users.reject(user.id).pipe(map(() => ({ gone: user.id }))), true);
  }

  makeAdmin(user: UserRow): void {
    this.change(user, { is_admin: true }, {
      title: 'Make admin', confirmText: 'Make admin',
      message: `Make ${user.username} an admin? They then see every project and can change everything here, accounts included.`,
    });
  }

  makePerson(user: UserRow): void {
    this.change(user, { is_admin: false }, {
      title: 'Make person', confirmText: 'Make person',
      message: `Take the admin role from ${user.username}? They then see only their own projects and none of the admin pages.`
        // An admin needs no permission for Unreal, a person does: the farm holds their queued work without it.
        + (user.may_send_unreal ? '' : ' Their Unreal renders wait until you let them use Unreal.'),
    });
  }

  letUseUnreal(user: UserRow): void {
    this.change(user, { may_send_unreal: true });
  }

  stopUnreal(user: UserRow): void {
    this.change(user, { may_send_unreal: false }, {
      title: 'Stop Unreal', confirmText: 'Stop Unreal',
      message: `Stop ${user.username} from using Unreal? They can start no new Unreal renders. Pieces that machines are working on `
        + 'are finished; the rest waits until you let them use Unreal again.',
    });
  }

  switchOff(user: UserRow): void {
    this.change(user, { is_active: false }, {
      title: 'Switch off account', confirmText: 'Switch off',
      message: `Switch off the account of ${user.username}? They can no longer sign in, and their connected computers no `
        + 'longer get in. Their projects stay, and renders they started go on.',
    });
  }

  switchOn(user: UserRow): void {
    this.change(user, { is_active: true });
  }

  resetPassword(user: UserRow): void {
    this.dialog.open<ResetPasswordDialogComponent, UserRow, UserRow>(ResetPasswordDialogComponent, { data: user })
      .afterClosed().pipe(filter((row): row is UserRow => !!row)).subscribe(row => {
        this.say(`${row.username} must choose a new password at the next sign-in.`);
        this.changes.next({ row });
      });
  }

  turnOffPhoneCode(user: UserRow): void {
    this.ask(user, {
      title: 'Turn off phone code', confirmText: 'Turn off',
      message: `Turn off the phone code of ${user.username}? They then sign in with the password alone, and are signed out `
        + `everywhere. Do this only when you are sure that ${user.username} asked for it.`,
    }, () => this.users.turnOffPhoneCode(user.id).pipe(map(row => ({ row }))));
  }

  remove(user: UserRow): void {
    this.ask(user, {
      title: 'Delete account', confirmText: 'Delete',
      message: `Delete the account of ${user.username}? ${moveText(user.project_count)} This cannot be undone.`,
    }, () => this.users.remove(user.id).pipe(
      tap(answer => this.say(`${user.username} was deleted. ${moveText(answer.moved_projects)}`)),
      map(() => ({ gone: user.id })),
    ), true);
  }

  private change(user: UserRow, body: ChangeUserBody, question?: ConfirmDialogData): void {
    const call = (): Observable<UserChange> => this.users.change(user.id, body).pipe(map(row => ({ row })));
    if (question) this.ask(user, question, call);
    else this.run(user, call());
  }

  private ask(user: UserRow, question: ConfirmDialogData, call: () => Observable<UserChange>, takesAway = false): void {
    asked(this.dialog, question).subscribe(() => this.run(user, call(), takesAway));
  }

  /** `takesAway`: an account that the server does not know any more is what was wanted; else that is a refusal. */
  private run(user: UserRow, call: Observable<UserChange>, takesAway = false): void {
    if (this.busy(user)) return;
    call.pipe(
      this.running.during(user.id),
      catchError((error: HttpErrorResponse) => {
        if (error.status === 404 && takesAway) return of<UserChange>({ gone: user.id });
        // The interceptor already says what a 403 means, and the page may not read the list any more.
        if (isForbidden(error)) return of();
        this.say(refusalText(error, error.status ? REFUSED : 'Sethlans does not answer. Try again.'));
        return error.status ? of<UserChange>({ reload: true }) : of();
      }),
    ).subscribe(change => this.changes.next(change));
  }

  private say(text: string): void {
    this.snackBar.open(text, 'Dismiss', { duration: 5000 });
  }
}
