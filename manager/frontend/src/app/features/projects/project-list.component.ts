// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, inject, OnInit, OnDestroy } from '@angular/core';
import { DatePipe } from '@angular/common';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { MatTableModule } from '@angular/material/table';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatSnackBar, MatSnackBarModule } from '@angular/material/snack-bar';
import { MatDialog, MatDialogModule } from '@angular/material/dialog';
import { Subscription, filter, switchMap } from 'rxjs';
import { AuthService } from '../../core/services/auth.service';
import { ViewportService } from '../../core/services/viewport.service';
import { ProjectService, Project } from '../../core/services/project.service';
import { serverErrorText } from '../../core/services/server-error-text.util';
import { CreateProjectDialogComponent } from './create-project-dialog.component';
import { deleteProjectMessage } from '../../shared/owner-text.util';
import { ConfirmDialogComponent, ConfirmDialogData } from '../../shared/confirm-dialog.component';

@Component({
  selector: 'app-project-list',
  standalone: true,
  imports: [
    DatePipe, RouterLink, MatTableModule, MatButtonModule,
    MatIconModule, MatProgressSpinnerModule, MatSnackBarModule, MatDialogModule,
  ],
  template: `
    <div class="header">
      <h1>Projects</h1>
      <!-- Not on a phone: there it is an entry of the menu. -->
      @if (!viewport.phone()) {
        <button mat-raised-button color="primary" class="new-project" (click)="openCreateDialog()">
          <mat-icon>add</mat-icon> New project
        </button>
      }
    </div>

    @if (loading) {
      <mat-spinner diameter="40" />
    } @else if (projects.length === 0) {
      <p class="empty-state">No projects yet. {{ viewport.phone() ? 'Choose New project in the menu' : "Click 'New project'" }} to get started.</p>
    } @else {
      <div class="table-scroll">
      <table mat-table [dataSource]="projects" class="full-width">
        <ng-container matColumnDef="name">
          <th mat-header-cell *matHeaderCellDef>Name</th>
          <td mat-cell *matCellDef="let p">
            <a [routerLink]="['/projects', p.id]">{{ p.name }}</a>
          </td>
        </ng-container>
        <ng-container matColumnDef="blender_version">
          <th mat-header-cell *matHeaderCellDef>Renderer</th>
          <td mat-cell *matCellDef="let p">
            @if (p.blender_version_details) {
              {{ p.blender_version_details.series }}
              ({{ p.blender_version_details.resolved_version }})
            } @else { Unreal {{ p.engine_build }} }
          </td>
        </ng-container>
        <ng-container matColumnDef="owner">
          <th mat-header-cell *matHeaderCellDef>Owner</th>
          <td mat-cell *matCellDef="let p" class="owner">{{ p.owner_username || '--' }}</td>
        </ng-container>
        <ng-container matColumnDef="created_at">
          <th mat-header-cell *matHeaderCellDef>Created</th>
          <td mat-cell *matCellDef="let p">{{ p.created_at | date:'mediumDate' }}</td>
        </ng-container>
        <ng-container matColumnDef="actions">
          <th mat-header-cell *matHeaderCellDef>Actions</th>
          <td mat-cell *matCellDef="let p">
            <button mat-icon-button color="warn"
                    (click)="confirmDelete(p)" title="Delete">
              <mat-icon>delete</mat-icon>
            </button>
          </td>
        </ng-container>
        <tr mat-header-row *matHeaderRowDef="displayedColumns"></tr>
        <tr mat-row *matRowDef="let row; columns: displayedColumns"></tr>
      </table>
      </div>
    }
  `,
  styles: [`
    .header { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px; margin-bottom: 16px; }
    .header h1 { margin: 0; }
    .full-width { width: 100%; }
    .empty-state { color: var(--dim); text-align: center; padding: 48px 0; }
  `],
})
export class ProjectListComponent implements OnInit, OnDestroy {
  private readonly projectService = inject(ProjectService);
  private readonly dialog = inject(MatDialog);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);
  protected readonly viewport = inject(ViewportService);
  private readonly snackBar = inject(MatSnackBar);
  private readonly auth = inject(AuthService);
  private sub?: Subscription;
  private newSub?: Subscription;

  projects: Project[] = [];
  loading = true;
  /** The owner column is for admins (UR-WEB-6); read live. */
  get displayedColumns(): string[] {
    return this.auth.isAdmin ? ['name', 'blender_version', 'owner', 'created_at', 'actions']
      : ['name', 'blender_version', 'created_at', 'actions'];
  }

  ngOnInit(): void {
    const failed = (): void => {
      this.loading = false;
      this.snackBar.open('Failed to load projects', 'Dismiss', { duration: 5000 });
    };
    this.sub = this.projectService.pollList(failed).subscribe({
      next: (projects) => { this.projects = projects; this.loading = false; },
      error: failed,
    });
    // `?new=1` comes from the menu; it goes at once, so a reload or Back does not ask again.
    this.newSub = this.route.queryParamMap.pipe(filter(params => params.get('new') === '1')).subscribe(() => {
      this.openCreateDialog();
      this.router.navigate([], {
        relativeTo: this.route, queryParams: { new: null }, queryParamsHandling: 'merge', replaceUrl: true,
      });
    });
  }

  ngOnDestroy(): void { this.sub?.unsubscribe(); this.newSub?.unsubscribe(); }

  openCreateDialog(): void {
    const ref = this.dialog.open(CreateProjectDialogComponent, {
      disableClose: true,
      width: '500px',
      // On a phone the entry that opened it has gone with the menu (#856).
      restoreFocus: this.viewport.phone() ? '.menu-btn' : true,
    });
    ref.afterClosed().subscribe((project: Project | undefined) => {
      if (project) {
        this.router.navigate(['/projects', project.id]);
      }
    });
  }

  confirmDelete(project: Project): void {
    const data: ConfirmDialogData = {
      title: 'Delete Project',
      message: deleteProjectMessage(project.name, this.auth.isAdmin, project.owner_username),
      confirmText: 'Delete',
    };
    this.dialog.open(ConfirmDialogComponent, { data }).afterClosed().pipe(
      filter((confirmed: boolean) => confirmed === true),
      switchMap(() => this.projectService.delete(project.id)),
    ).subscribe({
      next: () => this.snackBar.open('Project deleted', 'Dismiss', { duration: 3000 }),
      error: (err: unknown) =>
        this.snackBar.open(serverErrorText(err, 'Failed to delete project'), 'Dismiss', { duration: 5000 }),
    });
  }
}
