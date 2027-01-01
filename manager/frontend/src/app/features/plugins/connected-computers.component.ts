// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import {
  Component, ElementRef, EventEmitter, Input, OnChanges, OnDestroy, Output, SimpleChanges, inject, viewChild,
} from '@angular/core';
import { Observable, Subscription, filter, switchMap } from 'rxjs';
import { MatButtonModule } from '@angular/material/button';
import { MatDialog } from '@angular/material/dialog';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatSnackBar } from '@angular/material/snack-bar';
import { AuthService } from '../../core/services/auth.service';
import { BlenderClientService, ClientKind, ClientToken } from '../../core/services/blender-client.service';
import { refusalDetail } from '../../core/services/refusal-text.util';
import { ConfirmDialogComponent, ConfirmDialogData } from '../../shared/confirm-dialog.component';
import { focusKeeper } from '../../shared/keep-focus.util';
import { dayAndTime } from '../../shared/time-text.util';
import { CLIENT_KIND_TEXT, LIVE_RELOAD_MS } from './plugins-text.util';

/**
 * The computers connected with one client kind, with Revoke behind a
 * confirm dialog. Loads once; while `live` is true (a code is shown) it
 * reloads every 5 s and stops when `live` turns false.
 */
@Component({
  selector: 'app-connected-computers',
  standalone: true,
  // MatDialog and MatSnackBar come from the root injector (no Mat*Module here,
  // which would provide a second instance that a test's spy never sees).
  imports: [MatButtonModule, MatProgressSpinnerModule],
  template: `
    <div #place tabindex="-1">
    @if (loading) {
      <div class="loading"><mat-spinner diameter="32" /></div>
    } @else if (failed) {
      <p class="failed" role="alert">The connected computers could not be read.</p>
      <button mat-stroked-button type="button" class="try-again" (click)="load()">Try again</button>
    } @else if (rows.length === 0) {
      <p class="empty">No computers are connected.</p>
    } @else {
      <!-- The roles are written out because a table shown as cards loses its own. -->
      <table role="table" aria-label="Connected computers">
        <thead role="rowgroup">
          <tr role="row">
            <th role="columnheader" scope="col">Name</th>
            <th role="columnheader" scope="col">User</th>
            <th role="columnheader" scope="col">Created</th>
            <th role="columnheader" scope="col">Last used</th>
            <th role="columnheader" scope="col">Last address</th>
            <th role="columnheader" scope="col"><span class="cdk-visually-hidden">Actions</span></th>
          </tr>
        </thead>
        <tbody role="rowgroup">
          @for (row of rows; track row.id) {
            <tr role="row" class="computer">
              <th role="rowheader" scope="row" class="name">{{ row.name }}</th>
              <td role="cell" class="user"><span class="label" aria-hidden="true">User</span>{{ row.username }}</td>
              <td role="cell"><span class="label" aria-hidden="true">Created</span>{{ time(row.created_at) }}</td>
              <td role="cell" class="used"><span class="label" aria-hidden="true">Last used</span>{{ time(row.last_used_at) || 'Never' }}</td>
              <td role="cell" class="address"><span class="label" aria-hidden="true">Last address</span>{{ row.last_used_ip ?? '—' }}</td>
              <td role="cell" class="action">
                <button mat-button color="warn" type="button" class="revoke" [attr.aria-label]="'Revoke ' + row.name"
                        [disabled]="revokingId !== null" (click)="revoke(row)">Revoke</button>
              </td>
            </tr>
          }
        </tbody>
      </table>
    }
    </div>
  `,
  styles: [`
    :host { display: block; container: computers / inline-size; }
    table { width: 100%; border: 1px solid var(--line); border-spacing: 0; border-radius: 8px; background: var(--card); }
    th, td { padding: 9px 12px; text-align: left; font-weight: 400; overflow-wrap: anywhere; }
    thead th { color: var(--dim); font-size: 13px; font-weight: 600; }
    tbody th, tbody td { border-top: 1px solid var(--line); }
    tr > :first-child { padding-left: 20px; }
    .computer .name { font-weight: 600; }
    .action { text-align: right; }
    .label { display: none; }
    @container computers (max-width: 700px) {
      table, tbody { display: block; border: 0; background: none; }
      thead { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
      .computer {
        display: grid; grid-template-columns: repeat(auto-fill, minmax(135px, 1fr)); gap: 10px 16px;
        padding: 13px 16px; border: 1px solid var(--line); border-radius: 8px; background: var(--card);
      }
      .computer + .computer { margin-top: 14px; }
      .computer > th, .computer > td { padding: 0; border: 0; }
      .computer > .name, .computer > .action { grid-column: 1 / -1; }
      .action { text-align: left; }
      .action button { margin-left: -12px; }
      .label { display: block; color: var(--dim); font-size: 13px; }
    }
    .loading { display: flex; justify-content: center; padding: 24px; }
    .failed { color: var(--bad); }
    .empty { color: var(--dim); padding: 16px 0; }
  `],
})
export class ConnectedComputersComponent implements OnChanges, OnDestroy {
  private readonly service = inject(BlenderClientService);
  private readonly dialog = inject(MatDialog);
  private readonly snackBar = inject(MatSnackBar);
  private readonly auth = inject(AuthService);

  @Input({ required: true }) clientKind!: ClientKind;
  /** True while a code is shown: reload every 5 s. */
  @Input() live = false;
  /** Show only the signed-in user's own rows (the list answers an admin every user's). */
  @Input() ownOnly = false;
  /** Every loaded list of this kind's rows. */
  @Output() rowsChange = new EventEmitter<ClientToken[]>();

  rows: ClientToken[] = [];
  loading = true;
  /** The list could not be read, and none is shown. */
  failed = false;
  revokingId: number | null = null;

  protected readonly time = dayAndTime;
  private readonly place = viewChild.required<ElementRef<HTMLElement>>('place');
  /** "Try again" and "Revoke" go when they have done their work. */
  private readonly keepFocus = focusKeeper(this.place);
  private loadSub?: Subscription;
  private revokeSub?: Subscription;
  private loaded = false;

  ngOnChanges(changes: SimpleChanges): void {
    if (changes['clientKind']) this.loaded = false;
    if (this.live || !this.loaded) this.load();
    else this.loadSub?.unsubscribe();
  }

  load(): void {
    this.follow(this.live
      ? this.service.pollTokens(this.clientKind, LIVE_RELOAD_MS, () => this.loadFailed())
      : this.service.listTokens(this.clientKind));
  }

  ngOnDestroy(): void {
    this.loadSub?.unsubscribe();
    this.revokeSub?.unsubscribe();
  }

  /** Ask to confirm, then revoke the row's token and drop it from the table. */
  revoke(row: ClientToken): void {
    const data: ConfirmDialogData = {
      title: 'Revoke connection',
      message: CLIENT_KIND_TEXT[this.clientKind].revokeMessage(row.name),
      confirmText: 'Revoke',
    };
    this.revokeSub?.unsubscribe();
    this.revokeSub = this.dialog.open(ConfirmDialogComponent, { data }).afterClosed().pipe(
      filter((confirmed: boolean) => confirmed === true),
      switchMap(() => {
        this.revokingId = row.id;
        return this.service.revokeToken(row.id);
      }),
    ).subscribe({
      next: () => {
        this.revokingId = null;
        this.show(this.rows.filter(r => r.id !== row.id));
        this.snackBar.open(`Revoked ${row.name}`, 'Dismiss', { duration: 3000 });
      },
      error: (err: unknown) => {
        this.revokingId = null;
        this.snackBar.open(refusalDetail(err) ?? 'Failed to revoke', 'Dismiss', { duration: 5000 });
      },
    });
  }

  private follow(rows$: Observable<ClientToken[]>): void {
    this.loadSub?.unsubscribe();
    this.loadSub = rows$.subscribe({
      next: rows => {
        this.loaded = true;
        this.show(rows);
      },
      error: () => this.loadFailed(),
    });
  }

  private show(all: ClientToken[]): void {
    const rows = this.ownOnly ? all.filter(r => r.username === this.auth.user?.username) : all;
    this.keepFocus();
    this.rows = rows;
    this.loading = this.failed = false;
    this.rowsChange.emit(rows);
  }

  private loadFailed(): void {
    this.loading = false;
    if (!this.loaded) this.failed = true;
    else this.snackBar.open('Failed to load the connected computers', 'Dismiss', { duration: 5000 });
  }
}
