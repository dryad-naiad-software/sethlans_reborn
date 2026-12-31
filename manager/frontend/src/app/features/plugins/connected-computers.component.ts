// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import {
  Component, EventEmitter, Input, OnChanges, OnDestroy, Output, SimpleChanges, inject,
} from '@angular/core';
import { DatePipe } from '@angular/common';
import { Observable, Subscription, filter, switchMap } from 'rxjs';
import { MatButtonModule } from '@angular/material/button';
import { MatDialog } from '@angular/material/dialog';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatSnackBar } from '@angular/material/snack-bar';
import { MatTableModule } from '@angular/material/table';
import { AuthService } from '../../core/services/auth.service';
import { BlenderClientService, ClientKind, ClientToken } from '../../core/services/blender-client.service';
import { refusalDetail } from '../../core/services/refusal-text.util';
import { ConfirmDialogComponent, ConfirmDialogData } from '../../shared/confirm-dialog.component';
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
  imports: [DatePipe, MatButtonModule, MatProgressSpinnerModule, MatTableModule],
  template: `
    @if (loading) {
      <div class="loading"><mat-spinner diameter="32" /></div>
    } @else if (rows.length === 0) {
      <p class="empty">No computers are connected.</p>
    } @else {
      <div class="table-scroll">
      <table mat-table [dataSource]="rows">
        <ng-container matColumnDef="name">
          <th mat-header-cell *matHeaderCellDef>Name</th>
          <td mat-cell *matCellDef="let row">{{ row.name }}</td>
        </ng-container>
        <ng-container matColumnDef="username">
          <th mat-header-cell *matHeaderCellDef>User</th>
          <td mat-cell *matCellDef="let row">{{ row.username }}</td>
        </ng-container>
        <ng-container matColumnDef="created_at">
          <th mat-header-cell *matHeaderCellDef>Created</th>
          <td mat-cell *matCellDef="let row">{{ row.created_at | date:'medium' }}</td>
        </ng-container>
        <ng-container matColumnDef="last_used_at">
          <th mat-header-cell *matHeaderCellDef>Last used</th>
          <td mat-cell *matCellDef="let row">{{ row.last_used_at ? (row.last_used_at | date:'medium') : 'Never' }}</td>
        </ng-container>
        <ng-container matColumnDef="last_used_ip">
          <th mat-header-cell *matHeaderCellDef>Last address</th>
          <td mat-cell *matCellDef="let row">{{ row.last_used_ip ?? '—' }}</td>
        </ng-container>
        <ng-container matColumnDef="actions">
          <th mat-header-cell *matHeaderCellDef></th>
          <td mat-cell *matCellDef="let row">
            <button mat-button color="warn" class="revoke"
                    [disabled]="revokingId !== null" (click)="revoke(row)">
              Revoke
            </button>
          </td>
        </ng-container>
        <tr mat-header-row *matHeaderRowDef="columns"></tr>
        <tr mat-row *matRowDef="let row; columns: columns;"></tr>
      </table>
      </div>
    }
  `,
  styles: [`
    table { width: 100%; }
    .loading { display: flex; justify-content: center; padding: 24px; }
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

  readonly columns = ['name', 'username', 'created_at', 'last_used_at', 'last_used_ip', 'actions'];
  rows: ClientToken[] = [];
  loading = true;
  revokingId: number | null = null;

  private loadSub?: Subscription;
  private revokeSub?: Subscription;
  private loaded = false;

  ngOnChanges(changes: SimpleChanges): void {
    if (changes['clientKind']) this.loaded = false;
    if (this.live) {
      this.follow(this.service.pollTokens(this.clientKind, LIVE_RELOAD_MS, () => this.loadFailed()));
    } else if (!this.loaded) {
      this.follow(this.service.listTokens(this.clientKind));
    } else {
      this.loadSub?.unsubscribe();
    }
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
    this.rows = rows;
    this.loading = false;
    this.rowsChange.emit(rows);
  }

  private loadFailed(): void {
    this.loading = false;
    this.snackBar.open('Failed to load the connected computers', 'Dismiss', { duration: 5000 });
  }
}
