// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, inject, OnInit, OnDestroy, ViewChild } from '@angular/core';
import { DatePipe } from '@angular/common';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { MatButtonModule } from '@angular/material/button';
import { MatChipsModule } from '@angular/material/chips';
import { MatIconModule } from '@angular/material/icon';
import { MatDividerModule } from '@angular/material/divider';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatSnackBar, MatSnackBarModule } from '@angular/material/snack-bar';
import { MatDialog, MatDialogModule } from '@angular/material/dialog';
import { Subscription, switchMap, filter } from 'rxjs';
import { ProjectService, ProjectDetail } from '../../core/services/project.service';
import { AssetService, Asset } from '../../core/services/asset.service';
import { poll } from '../../core/services/polling.util';
import { serverErrorText } from '../../core/services/server-error-text.util';
import { JobCreateFormComponent } from './job-create-form.component';
import { JobCreateDialogData, JobPrefillData } from './job-create-form.types';
import { ProjectJobsTableComponent } from './project-jobs-table.component';
import { deleteProjectMessage } from '../../shared/owner-text.util';
import { ConfirmDialogComponent, ConfirmDialogData } from '../../shared/confirm-dialog.component';
import { SequenceSubmitDialogComponent, SequenceSubmitDialogData } from './sequence-submit-dialog.component';
import { SequenceShotRequest, SequenceVersionsComponent } from './sequence-versions.component';
import { AuthService } from '../../core/services/auth.service';
import { UnrealMeasurementKeysComponent } from './unreal-measurement-keys.component';
import { ProjectPauseButtonComponent } from './project-pause-button.component';
import { ProjectSceneSectionComponent } from './project-scene-section.component';

@Component({
  selector: 'app-project-detail',
  standalone: true,
  imports: [
    DatePipe, RouterLink, MatButtonModule, MatIconModule, MatChipsModule, ProjectPauseButtonComponent,
    MatDividerModule, MatProgressSpinnerModule, MatSnackBarModule,
    MatDialogModule, ProjectJobsTableComponent, SequenceVersionsComponent, UnrealMeasurementKeysComponent,
    ProjectSceneSectionComponent,
  ],
  template: `
    @if (loading) {
      <mat-spinner diameter="40" />
    } @else if (project) {
      <a mat-button routerLink="/projects"><mat-icon>arrow_back</mat-icon> Back</a>
      <div class="header">
        <div>
          <h1>{{ project.name }} @if (project.is_paused) { <mat-chip-set><mat-chip>Paused</mat-chip></mat-chip-set> }</h1>
          <p class="subtitle">
            @if (project.blender_version_details) {
              Blender {{ project.blender_version_details.series }}
              ({{ project.blender_version_details.resolved_version }})
            } @else { Unreal {{ project.engine_build }} }
            @if (asset) { &middot; {{ asset.name }} }
            &middot; Created {{ project.created_at | date:'mediumDate' }}
          </p>
        </div>
        <div class="header-actions">
          <app-project-pause-button [projectId]="project.id" [paused]="project.is_paused === true"
            [resumeAllowed]="project.renderer !== 'UNREAL' || auth.canSendUnreal"
            (projectChange)="setProject($event)" (reload)="reloadProject()" />
          <button mat-raised-button color="warn" (click)="confirmDelete()" [disabled]="deleting">
            <mat-icon>delete</mat-icon> Delete
          </button>
        </div>
      </div>
      <app-unreal-measurement-keys [keys]="project.unreal_measurement?.keys ?? null" />
      @if (asset && asset.scene_status) {
        <app-project-scene-section [asset]="asset" (assetChange)="setAsset($event)" (stale)="fetchAsset(project.id)"
          [blenderSeries]="project.blender_version_details?.series ?? null" />
      }
      <mat-divider />
      <div class="jobs-header">
        <h2>Jobs</h2>
        <div class="jobs-actions">
          <button mat-raised-button color="warn" (click)="cancelAllJobs()"
                  [disabled]="activeJobCount === 0">
            <mat-icon>cancel</mat-icon> Cancel All
          </button>
          @if (project.renderer === 'UNREAL' && auth.canSendUnreal) {
            <button mat-raised-button color="primary" class="render-sequence" (click)="openSequenceSubmit()"
                    [disabled]="!asset">
              <mat-icon>movie</mat-icon> Render sequence
            </button>
          }
          <button mat-raised-button color="primary" (click)="openCreateRender()"
                  [disabled]="!asset || project.renderer === 'UNREAL' || asset.scene_status === 'choose'">
            <mat-icon>add</mat-icon> Create Job
          </button>
        </div>
      </div>
      @if (project.renderer === 'UNREAL') {
        <app-sequence-versions #versions [projectId]="project.id"
          (newShotVersion)="openSequenceSubmit($event)" />
        <mat-divider />
      }
      <app-project-jobs-table #jobsTable [projectId]="project.id"
        (activeJobCount)="activeJobCount = $event"
        (rerender)="openCreateRender($event)" />
    } @else {
      <p>Project not found.</p>
    }
  `,
  styles: [`
    .header { display: flex; justify-content: space-between; align-items: flex-start; flex-wrap: wrap; gap: 8px; }
    h1 { margin-bottom: 4px; }
    .subtitle { color: var(--dim); margin: 0 0 4px; }
    .header-actions { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
    mat-divider { margin: 16px 0; }
    .jobs-header {
      display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px; flex-wrap: wrap; gap: 8px;
    }
    .jobs-header h2 { margin: 0; }
    .jobs-actions { display: flex; gap: 8px; flex-wrap: wrap; }
  `],
})
export class ProjectDetailComponent implements OnInit, OnDestroy {
  @ViewChild('jobsTable') jobsTable?: ProjectJobsTableComponent;
  @ViewChild('versions') versions?: SequenceVersionsComponent;

  private readonly route = inject(ActivatedRoute);
  private readonly router = inject(Router);
  private readonly projectService = inject(ProjectService);
  private readonly assetService = inject(AssetService);
  private readonly snackBar = inject(MatSnackBar);
  private readonly dialog = inject(MatDialog);
  protected readonly auth = inject(AuthService);
  private projectSub?: Subscription;
  private assetSub?: Subscription;

  project: ProjectDetail | null = null;
  asset: Asset | null = null;
  assets: Asset[] = [];
  loading = true;
  deleting = false;
  activeJobCount = 0;

  ngOnInit(): void {
    const failed = (): void => {
      this.loading = false;
      this.snackBar.open('Failed to load project', 'Dismiss', { duration: 5000 });
    };
    this.projectSub = this.route.paramMap.pipe(
      switchMap(params => {
        const id = params.get('id')!;
        this.fetchAsset(id);
        return poll(() => this.projectService.get(id), failed);
      }),
    ).subscribe({
      next: (p) => { this.project = p; this.loading = false; },
      error: failed,
    });
  }

  ngOnDestroy(): void {
    this.projectSub?.unsubscribe();
    this.assetSub?.unsubscribe();
  }

  setProject(p: ProjectDetail): void { this.project = p; this.jobsTable?.triggerRefresh(); }

  reloadProject(): void {
    if (this.project) this.projectService.get(this.project.id).subscribe({ next: p => this.setProject(p), error: () => undefined /* the next poll retries */ });
  }

  /** The delete dialog; an admin sees the owner named (UR-WEB-6). */
  confirmDelete(): void {
    if (!this.project) return;
    const data: ConfirmDialogData = {
      title: 'Delete Project', confirmText: 'Delete',
      message: deleteProjectMessage(this.project.name, this.auth.isAdmin, this.project.owner_username),
    };
    this.dialog.open(ConfirmDialogComponent, { data }).afterClosed().pipe(
      filter((confirmed: boolean) => confirmed === true),
    ).subscribe(() => this.deleteProject());
  }

  deleteProject(): void {
    if (!this.project) return;
    this.deleting = true;
    this.projectService.delete(this.project.id).subscribe({
      next: () => {
        this.snackBar.open('Project deleted', 'Dismiss', { duration: 3000 });
        this.router.navigate(['/projects']);
      },
      error: (err: unknown) => {
        this.deleting = false;
        this.snackBar.open(serverErrorText(err, 'Failed to delete project'), 'Dismiss', { duration: 5000 });
      },
    });
  }

  cancelAllJobs(): void {
    if (!this.project) return;
    const data: ConfirmDialogData = {
      title: 'Cancel All Jobs',
      message: 'Cancel all queued, paused, and in-progress jobs for this project?',
    };
    this.dialog.open(ConfirmDialogComponent, { data }).afterClosed().pipe(
      filter((confirmed: boolean) => confirmed === true),
      switchMap(() => this.projectService.cancelAllJobs(this.project!.id)),
    ).subscribe({
      next: (res) => {
        this.snackBar.open(`Canceled ${res.canceled} jobs`, 'Dismiss', { duration: 3000 });
        this.jobsTable?.triggerRefresh();
      },
      error: () => this.snackBar.open('Failed to cancel jobs', 'Dismiss', { duration: 5000 }),
    });
  }

  openCreateRender(prefill?: JobPrefillData): void {
    if (!this.project || !this.asset || this.project.renderer === 'UNREAL' || this.asset.scene_status === 'choose') return;
    const data: JobCreateDialogData = {
      projectId: this.project.id, assetId: this.asset.id,
      // Blender scenes SC-FM-2: prefill from the scene's own settings once its read is ready.
      sceneInfo: this.asset.scene_status === 'ready' ? this.asset.scene_info : null,
      blenderSeries: this.project.blender_version_details?.series ?? null,
      ...(prefill ? { prefill } : {}),
    };
    this.dialog.open(JobCreateFormComponent, { width: '700px', data });
  }

  /** FR-SU-1: the sequence submit dialog; from a shot row, only that shot ticked. */
  openSequenceSubmit(request?: SequenceShotRequest): void {
    if (!this.project || !this.asset || this.project.renderer !== 'UNREAL' || !this.auth.canSendUnreal) return;
    const data: SequenceSubmitDialogData = { project: this.project, assets: this.assets };
    if (request) {
      const v = request.version;
      data.prefill = { asset: v.asset, map: v.map, sequence: v.sequence, preset: v.preset, shots: [request.shot] };
    }
    this.dialog.open(SequenceSubmitDialogComponent, { width: '700px', data }).afterClosed()
      .subscribe(() => this.versions?.refresh());
  }

  /** A scene call answered with the refreshed asset: the job form reads it from here. */
  setAsset(asset: Asset): void {
    this.asset = asset;
    this.assets = this.assets.map(a => (a.id === asset.id ? asset : a));
  }

  fetchAsset(projectId: string): void {
    this.assetSub?.unsubscribe();
    this.assetSub = this.assetService.list({ project: projectId }).subscribe({
      next: (assets) => { this.assets = assets; this.asset = assets.length > 0 ? assets[0] : null; },
      error: () => {
        this.snackBar.open('Failed to load asset', 'Dismiss', { duration: 5000 });
      },
    });
  }
}
