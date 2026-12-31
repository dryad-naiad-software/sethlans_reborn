// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, inject, OnInit, OnDestroy } from '@angular/core';
import { CommonModule } from '@angular/common';
import { MatTableModule } from '@angular/material/table';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatChipsModule } from '@angular/material/chips';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { Subscription } from 'rxjs';
import { WorkerService, Worker } from '../../core/services/worker.service';
import { WorkerCardsComponent } from './worker-cards.component';
import { statusLabel } from './worker-status.util';
import { WorkerActionsComponent } from './worker-actions.component';
import { WorkerBenchmarksComponent } from './worker-benchmarks.component';
import { EnrollmentKeyPanelComponent } from './enrollment-key-panel.component';
import { WorkerVersionComponent } from './worker-version.component';
import { WorkerCardPatch, WorkerRow, toRow } from './worker-row.util';

@Component({
  selector: 'app-worker-list',
  standalone: true,
  imports: [
    CommonModule, MatTableModule, MatButtonModule, MatIconModule,
    MatChipsModule, MatProgressSpinnerModule, WorkerCardsComponent, WorkerActionsComponent,
    EnrollmentKeyPanelComponent, WorkerBenchmarksComponent, WorkerVersionComponent,
  ],
  template: `
    <h1>Machines</h1>
    <app-enrollment-key-panel (pendingRemoved)="reload()" />
    <p class="update-failed" role="status">
      @if (updateFailed && !loading) { Last update failed. Retrying. }
    </p>

    @if (loading) {
      <mat-spinner diameter="40" />
    } @else {
      <div class="table-scroll">
      <table mat-table [dataSource]="workers" [trackBy]="trackById"
             multiTemplateDataRows class="full-width">
        <ng-container matColumnDef="expand">
          <th mat-header-cell *matHeaderCellDef><span class="cdk-visually-hidden">Cards</span></th>
          <td mat-cell *matCellDef="let w">
            <button mat-icon-button type="button" class="expand-toggle" (click)="toggle(w.id)"
                    [attr.aria-expanded]="expandedIds.has(w.id)" [attr.aria-controls]="'worker-cards-' + w.id"
                    [attr.aria-label]="(expandedIds.has(w.id) ? 'Hide' : 'Show') + ' graphics cards of ' + w.name">
              <mat-icon>{{ expandedIds.has(w.id) ? 'expand_less' : 'expand_more' }}</mat-icon>
            </button>
          </td>
        </ng-container>
        <ng-container matColumnDef="name">
          <th mat-header-cell *matHeaderCellDef>Name</th>
          <td mat-cell *matCellDef="let w">
            <span class="worker-name">{{ w.name }}</span>
            <span class="worker-hostname">{{ w.hostname }}</span>
            @if (w.set_up_with_manager) {
              <div class="set-up-note">Set up with the manager</div>
            }
            @if (w.approval === 'pending') {
              <div class="pending-info">
                Verify code <strong class="verify-code">{{ w.verify_code ?? 'none yet' }}</strong>
                from <span class="enroll-ip">{{ w.enroll_ip ?? 'unknown address' }}</span>.
                Check that this code matches the one shown on the worker before you accept.
              </div>
            }
            <app-worker-version [worker]="w" />
            @if (w.unrealText) {
              <div class="set-up-note unreal-system">{{ w.unrealText }}</div>
            }
            <app-worker-benchmarks [worker]="w" (reload)="reload()" />
          </td>
        </ng-container>
        <ng-container matColumnDef="ip_address">
          <th mat-header-cell *matHeaderCellDef>IP Address</th>
          <td mat-cell *matCellDef="let w">{{ w.ip_address }}</td>
        </ng-container>
        <ng-container matColumnDef="status">
          <th mat-header-cell *matHeaderCellDef>Status</th>
          <td mat-cell *matCellDef="let w">
            <mat-chip-set><mat-chip [class]="'status-chip status-' + w.status">{{ statusLabel(w.status) }}</mat-chip></mat-chip-set>
          </td>
        </ng-container>
        <ng-container matColumnDef="actions">
          <th mat-header-cell *matHeaderCellDef><span class="cdk-visually-hidden">Actions</span></th>
          <td mat-cell *matCellDef="let w">
            <app-worker-actions [worker]="w" (changed)="applyWorker($event)" (removed)="removeWorker($event)" (reload)="reload()" />
          </td>
        </ng-container>
        <ng-container matColumnDef="cpu_name">
          <th mat-header-cell *matHeaderCellDef>CPU</th>
          <td mat-cell *matCellDef="let w">{{ w.cpu_name }}</td>
        </ng-container>
        <ng-container matColumnDef="gpu_name">
          <th mat-header-cell *matHeaderCellDef>GPU</th>
          <td mat-cell *matCellDef="let w">
            <span class="gpu-text">{{ w.gpuText }}</span>
            @if (w.alertCount > 0 || w.pending) {
              <mat-chip-set class="card-chips">
                @if (w.alertCount > 0) {
                  <mat-chip class="card-alert-chip">Card alert ({{ w.alertCount }})</mat-chip>
                }
                @if (w.pending) {
                  <mat-chip class="change-pending-chip">Change pending</mat-chip>
                }
              </mat-chip-set>
            }
          </td>
        </ng-container>
        <ng-container matColumnDef="ui_url">
          <th mat-header-cell *matHeaderCellDef>Worker UI</th>
          <td mat-cell *matCellDef="let w">
            @if (w.uiUrl) {
              <a mat-icon-button [href]="w.uiUrl" target="_blank" rel="noopener noreferrer"
                 [attr.aria-label]="'Open the worker page of ' + w.name">
                <mat-icon>open_in_new</mat-icon>
              </a>
            } @else {
              <span class="no-ui">N/A</span>
            }
          </td>
        </ng-container>
        <ng-container matColumnDef="last_heartbeat">
          <th mat-header-cell *matHeaderCellDef>Last Heartbeat</th>
          <td mat-cell *matCellDef="let w">{{ w.last_heartbeat | date:'medium' }}</td>
        </ng-container>
        <ng-container matColumnDef="cards">
          <td mat-cell *matCellDef="let w" class="cards-cell" [id]="'worker-cards-' + w.id"
              [attr.colspan]="displayedColumns.length">
            @if (expandedIds.has(w.id)) {
              <app-worker-cards [worker]="w" [uiUrl]="w.uiUrl"
                                (cardsUpdated)="applyCardUpdate(w.id, $event)" />
            }
          </td>
        </ng-container>
        <tr mat-header-row *matHeaderRowDef="displayedColumns"></tr>
        <tr mat-row *matRowDef="let w; columns: displayedColumns" class="worker-row"
            [class.card-alert-row]="w.alertCount > 0"></tr>
        <tr mat-row *matRowDef="let w; columns: detailColumns" class="cards-row"
            [class.collapsed]="!expandedIds.has(w.id)"></tr>
      </table>
      </div>
    }
  `,
  styles: [`
    .full-width { width: 100%; }
    .no-ui { color: var(--dim); }
    .update-failed { color: var(--bad); margin: 0 0 8px; min-height: 1.25em; }
    .card-alert-row > td:first-child { box-shadow: inset 4px 0 0 var(--bad); }
    .card-chips { display: inline-block; margin-left: 8px; vertical-align: middle; }
    .card-alert-chip {
      --mat-chip-elevated-container-color: var(--bad);
      --mat-chip-label-text-color: var(--card);
      --mat-chip-outline-color: var(--bad);
    }
    .change-pending-chip {
      --mat-chip-outline-color: var(--run);
      --mat-chip-label-text-color: var(--run);
    }
    .cards-row.collapsed { height: 0; }
    .cards-row.collapsed > .cards-cell { padding-top: 0; padding-bottom: 0; }
    .worker-hostname { display: block; color: var(--dim); font-size: 12px; }
    .set-up-note { color: var(--dim); font-size: 12px; }
    .pending-info { margin-top: 4px; color: var(--hold); max-width: 360px; }
    .status-PENDING, .status-DISABLED, .status-OFFLINE { --mat-chip-label-text-color: var(--bad); }
    .worker-row > td { border-bottom-width: 0; }
  `],
})
export class WorkerListComponent implements OnInit, OnDestroy {
  private readonly workerService = inject(WorkerService);
  private sub?: Subscription;
  private reloadSub?: Subscription;

  workers: WorkerRow[] = [];
  loading = true;
  /** True after a failed poll until the next successful one; the rows stay as they were (#261). */
  updateFailed = false;
  /** Ids of the expanded workers; kept across polls (R1). */
  readonly expandedIds = new Set<number>();
  displayedColumns = [
    'expand', 'name', 'ip_address', 'status', 'actions', 'cpu_name',
    'gpu_name', 'ui_url', 'last_heartbeat',
  ];
  readonly detailColumns = ['cards'];

  /** Rows are matched by worker id, so a poll's new objects keep the row views and their children. */
  readonly trackById = (_index: number, row: WorkerRow): number => row.id;

  readonly statusLabel = statusLabel;

  ngOnInit(): void {
    const failed = (): void => { this.loading = false; this.updateFailed = true; };
    this.sub = this.workerService.pollList(failed).subscribe({
      next: (workers) => {
        this.workers = workers.map(w => toRow(w));
        this.pruneExpanded();
        this.loading = false;
        this.updateFailed = false;
      },
      // Only a 401/403 ends polling; nothing retries then, so no "Retrying" note.
      error: () => { this.loading = false; this.updateFailed = false; },
    });
  }

  ngOnDestroy(): void { this.sub?.unsubscribe(); this.reloadSub?.unsubscribe(); }

  /** Loads the list once now (a code changed, a token action ran, pending workers were removed). */
  reload(): void {
    this.reloadSub?.unsubscribe();
    this.reloadSub = this.workerService.list().subscribe({
      next: workers => { this.workers = workers.map(w => toRow(w)); this.pruneExpanded(); },
      error: () => undefined, // the next poll shows the failure
    });
  }

  toggle(id: number): void {
    if (this.expandedIds.has(id)) {
      this.expandedIds.delete(id);
    } else {
      this.expandedIds.add(id);
    }
  }

  /** Applies a card action's answer to its row at once, without waiting for the next poll. */
  applyCardUpdate(id: number, patch: WorkerCardPatch): void {
    this.workers = this.workers.map(w => w.id === id ? toRow({ ...w, ...patch }) : w);
  }

  /** Replaces a row with an admin action's answer; keeps the benchmark lines, as the answers carry null for them. */
  applyWorker(answer: Worker): void {
    this.workers = this.workers.map(w => w.uuid === answer.uuid
      ? toRow({ ...w, ...answer, benchmark_display: answer.benchmark_display ?? w.benchmark_display })
      : w);
  }

  removeWorker(uuid: string): void {
    this.workers = this.workers.filter(w => w.uuid !== uuid);
    this.pruneExpanded();
  }

  private pruneExpanded(): void {
    const ids = new Set(this.workers.map(w => w.id));
    for (const id of [...this.expandedIds]) {
      if (!ids.has(id)) this.expandedIds.delete(id);
    }
  }
}
