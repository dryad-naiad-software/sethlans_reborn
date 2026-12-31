// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, OnDestroy, OnInit, inject } from '@angular/core';
import { MatCardModule } from '@angular/material/card';
import { MatIconModule } from '@angular/material/icon';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { Subscription } from 'rxjs';
import { FarmSummary, FarmSummaryService } from '../../core/services/farm-summary.service';
import { jobsAheadText } from './farm-summary.util';

/** The farm summary a person sees on the dashboard (UR-WEB-2, UR-FS-2). */
@Component({
  selector: 'app-farm-summary',
  standalone: true,
  imports: [MatCardModule, MatIconModule, MatProgressSpinnerModule],
  template: `
    @if (loading) {
      <mat-spinner class="loading" diameter="40" />
    } @else if (summary; as s) {
      <div class="stats-grid">
        <mat-card>
          <mat-card-header>
            <mat-icon mat-card-avatar>computer</mat-icon>
            <mat-card-title class="machines">{{ s.machines_busy }} / {{ s.machines_online }}</mat-card-title>
            <mat-card-subtitle>Machines busy / online</mat-card-subtitle>
          </mat-card-header>
        </mat-card>
      </div>
      @if (s.queue_paused) {
        <p class="queue-paused">The whole queue is paused: no work starts until it is resumed.</p>
      }
      @if (ahead(s); as text) {
        <p class="jobs-ahead">{{ text }}</p>
      } @else {
        <p class="no-work">No work queued.</p>
      }
    }
  `,
  styles: [`
    .stats-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(200px, 1fr)); gap: 16px; margin: 16px 0; }
    .queue-paused { color: var(--hold); font-weight: 600; }
  `],
})
export class FarmSummaryComponent implements OnInit, OnDestroy {
  private readonly service = inject(FarmSummaryService);
  private sub?: Subscription;

  summary: FarmSummary | null = null;
  loading = true;
  readonly ahead = jobsAheadText;

  ngOnInit(): void {
    this.sub = this.service.pollSummary().subscribe({
      next: (s) => { this.summary = s; this.loading = false; },
      error: () => { this.loading = false; }, // the interceptor shows the refusal
    });
  }

  ngOnDestroy(): void { this.sub?.unsubscribe(); }
}
