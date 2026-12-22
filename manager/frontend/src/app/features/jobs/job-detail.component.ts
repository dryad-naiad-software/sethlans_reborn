// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, inject, OnInit, OnDestroy } from '@angular/core';
import { CommonModule } from '@angular/common';
import { ActivatedRoute } from '@angular/router';
import { MatCardModule } from '@angular/material/card';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { Subscription, switchMap } from 'rxjs';
import { AuthService } from '../../core/services/auth.service';
import { JobService, Job } from '../../core/services/job.service';
import { showsCyclesFeatureSet } from '../../core/services/blender-version.util';
import { attemptNote } from '../../core/services/job-attempt.util';
import { MachineRowsComponent } from '../../shared/machine-rows.component';

@Component({
  selector: 'app-job-detail',
  standalone: true,
  imports: [CommonModule, MatCardModule, MatProgressSpinnerModule, MachineRowsComponent],
  template: `
    @if (loading) {
      <mat-spinner diameter="40" />
    } @else if (job) {
      <h1>Job #{{ job.id }} — {{ job.name }}</h1>

      <mat-card>
        <mat-card-content>
          <div class="detail-grid">
            <div><strong>Status:</strong> {{ job.status_display }}</div>
            <div><strong>Render Engine:</strong> {{ job.render_engine }}</div>
            <div><strong>Render Device:</strong> {{ job.render_device }}</div>
            @if (showsFeatureSet(job)) {
              <div><strong>Cycles Feature Set:</strong> {{ job.cycles_feature_set }}</div>
            }
            <div><strong>Frames:</strong> {{ job.start_frame }} - {{ job.end_frame }}</div>
            @if (auth.isAdmin) {
              <div><strong>Worker:</strong> {{ job.assigned_worker_name || job.assigned_worker_hostname || 'Unassigned' }}</div>
            }
            <div><strong>Submitted:</strong> {{ job.submitted_at | date:'medium' }}</div>
            @if (job.queued_at) {
              <div><strong>Queued:</strong> {{ job.queued_at | date:'medium' }}</div>
            }
            @if (attemptLine(job); as note) {
              <div class="attempt-note">{{ note }}</div>
            }
            @if (job.routing_note) {
              <div class="routing-note">{{ job.routing_note }}</div>
            }
          </div>
          <app-machine-rows [machines]="job.unreal_machines" />
        </mat-card-content>
      </mat-card>

      @if (job.output_file) {
        <mat-card class="output-card">
          <mat-card-header>
            <mat-card-title>Output</mat-card-title>
          </mat-card-header>
          <mat-card-content>
            <img [src]="job.output_file" alt="Render output" class="output-image" />
          </mat-card-content>
        </mat-card>
      }
    } @else {
      <p>Job not found.</p>
    }
  `,
  styles: [`
    .detail-grid {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 12px;
    }
    .output-card { margin-top: 16px; }
    .output-image { max-width: 100%; height: auto; }
  `],
})
export class JobDetailComponent implements OnInit, OnDestroy {
  private readonly route = inject(ActivatedRoute);
  protected readonly auth = inject(AuthService);
  private readonly jobService = inject(JobService);
  private sub?: Subscription;

  job: Job | null = null;
  loading = true;
  /** Cycles feature set only for Cycles jobs on Blender below 5.0 (#244). */
  readonly showsFeatureSet = showsCyclesFeatureSet;
  /** Blender's routing note already says "Retry n of 2: ..." so the attempt line is left out then. */
  attemptLine(job: Job): string | null {
    return job.routing_note?.startsWith('Retry ') ? null : attemptNote(job);
  }

  ngOnInit(): void {
    this.sub = this.route.paramMap.pipe(
      switchMap(params => this.jobService.pollDetail(
        Number(params.get('id')), () => { this.loading = false; },
      )),
    ).subscribe({
      next: (job) => { this.job = job; this.loading = false; },
      error: () => { this.loading = false; },
    });
  }

  ngOnDestroy(): void { this.sub?.unsubscribe(); }
}
