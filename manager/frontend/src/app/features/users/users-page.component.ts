// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, OnInit, inject } from '@angular/core';
import { DatePipe } from '@angular/common';
import { filter } from 'rxjs';
import { MatButtonModule } from '@angular/material/button';
import { MatDialog } from '@angular/material/dialog';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatTableModule } from '@angular/material/table';
import { isForbidden, refusalText } from '../../core/services/refusal-text.util';
import { UserAdminService, UserRow } from '../../core/services/user-admin.service';
import { AccountSettingsComponent } from './account-settings.component';
import { UserCreateDialogComponent } from './user-create-dialog.component';
import { UserRowActionsComponent } from './user-row-actions.component';

/** The Users page (UR-WEB-5), admins only: the accounts, their actions, and the sign-up settings. */
@Component({
  selector: 'app-users-page',
  standalone: true,
  imports: [DatePipe, MatButtonModule, MatProgressSpinnerModule, MatTableModule, AccountSettingsComponent, UserRowActionsComponent],
  template: `
    <div class="page-header">
      <h1>Users</h1>
      <button mat-raised-button color="primary" type="button" class="create-btn" (click)="create()">
        Create account
      </button>
    </div>
    <app-account-settings />
    @if (message) {
      <p class="error page-error" role="alert">{{ message }}</p>
    }
    @if (loading) {
      <mat-spinner diameter="32" class="loading" />
    }
    <div class="table-scroll">
    <table mat-table [dataSource]="rows" class="users-table">
      <ng-container matColumnDef="username">
        <th mat-header-cell *matHeaderCellDef>Username</th>
        <td mat-cell *matCellDef="let row">{{ row.username }}@if (row.email) { <small> ({{ row.email }})</small> }</td>
      </ng-container>
      <ng-container matColumnDef="role">
        <th mat-header-cell *matHeaderCellDef>Role</th>
        <td mat-cell *matCellDef="let row">{{ row.role }}</td>
      </ng-container>
      <ng-container matColumnDef="state">
        <th mat-header-cell *matHeaderCellDef>State</th>
        <td mat-cell *matCellDef="let row" class="state-cell">{{ stateText(row) }}</td>
      </ng-container>
      <ng-container matColumnDef="projects">
        <th mat-header-cell *matHeaderCellDef>Projects</th>
        <td mat-cell *matCellDef="let row">{{ row.project_count }}</td>
      </ng-container>
      <ng-container matColumnDef="created">
        <th mat-header-cell *matHeaderCellDef>Created</th>
        <td mat-cell *matCellDef="let row">{{ row.created_at ? (row.created_at | date:'mediumDate') : '' }}</td>
      </ng-container>
      <ng-container matColumnDef="scenes">
        <th mat-header-cell *matHeaderCellDef>Scenes</th>
        <td mat-cell *matCellDef="let row" class="scenes-cell">{{ sceneText(row.scene_bytes) }}</td>
      </ng-container>
      <ng-container matColumnDef="last_login">
        <th mat-header-cell *matHeaderCellDef>Last sign-in</th>
        <td mat-cell *matCellDef="let row">{{ row.last_login ? (row.last_login | date:'short') : 'Never' }}</td>
      </ng-container>
      <ng-container matColumnDef="actions">
        <th mat-header-cell *matHeaderCellDef>Actions</th>
        <td mat-cell *matCellDef="let row">
          <app-user-row-actions [row]="row" (updated)="replace($event)" (removed)="drop($event)"
                                (failed)="fail($event)" />
        </td>
      </ng-container>
      <tr mat-header-row *matHeaderRowDef="columns"></tr>
      <tr mat-row *matRowDef="let row; columns: columns"></tr>
    </table>
    </div>
  `,
  styles: [`
    .page-header { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px; margin-bottom: 16px; }
    .page-header h1 { margin: 0; }
    .users-table { width: 100%; }
    .error { color: var(--bad); }
    .loading { margin: 16px 0; }
  `],
})
export class UsersPageComponent implements OnInit {
  private readonly users = inject(UserAdminService);
  private readonly dialog = inject(MatDialog);

  readonly columns = ['username', 'role', 'state', 'projects', 'scenes', 'created', 'last_login', 'actions'];
  rows: UserRow[] = [];
  message = '';
  /** True until the first answer of the list. */
  loading = true;

  ngOnInit(): void {
    this.load();
  }

  stateText(row: UserRow): string {
    return row.state === 'pending' ? 'waiting for approval' : row.state;
  }

  /** The scene total of an account in GB (1 GB = 1024 MiB, as the scene limit counts). */
  sceneText(bytes: number): string {
    return `${(bytes / 1024 ** 3).toFixed(bytes >= 1024 ** 3 ? 1 : 2)} GB`;
  }

  load(): void {
    this.users.list().subscribe({
      next: rows => { this.rows = rows; this.loading = false; },
      error: err => {
        this.loading = false;
        this.message = isForbidden(err) ? '' : refusalText(err, 'The accounts could not be loaded.');
      },
    });
  }

  create(): void {
    this.dialog.open(UserCreateDialogComponent).afterClosed()
      .pipe(filter((row): row is UserRow => !!row))
      .subscribe(row => { this.rows = [...this.rows, row]; this.message = ''; });
  }

  replace(row: UserRow): void {
    this.rows = this.rows.map(r => r.id === row.id ? row : r);
    this.message = '';
  }

  drop(id: number): void {
    this.rows = this.rows.filter(r => r.id !== id);
    this.message = '';
  }

  /**
   * Shows the refusal's own sentence (not a 403's: the row actions leave it to the interceptor),
   * then reads the list again (the row may have changed or gone).
   */
  fail(text: string): void {
    this.load();
    this.message = text;
  }
}
