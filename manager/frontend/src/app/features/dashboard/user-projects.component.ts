// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, OnDestroy, OnInit, inject } from '@angular/core';
import { RouterLink } from '@angular/router';
import { MatListModule } from '@angular/material/list';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { Subscription } from 'rxjs';
import { Project, ProjectService } from '../../core/services/project.service';

/** A person's own projects on the dashboard (UR-WEB-2); the API scopes the list. */
@Component({
  selector: 'app-user-projects',
  standalone: true,
  imports: [RouterLink, MatListModule, MatProgressSpinnerModule],
  template: `
    <h2>Your projects</h2>
    @if (loading) {
      <mat-spinner class="loading" diameter="40" />
    } @else if (projects.length === 0) {
      <p class="no-projects">No projects yet.</p>
    } @else {
      <mat-nav-list>
        @for (p of projects; track p.id) {
          <a mat-list-item class="project-link" [routerLink]="['/projects', p.id]">{{ p.name }}</a>
        }
      </mat-nav-list>
    }
  `,
})
export class UserProjectsComponent implements OnInit, OnDestroy {
  private readonly service = inject(ProjectService);
  private sub?: Subscription;

  projects: Project[] = [];
  loading = true;

  ngOnInit(): void {
    this.sub = this.service.pollList().subscribe({
      next: (projects) => { this.projects = projects; this.loading = false; },
      error: () => { this.loading = false; }, // the interceptor shows the refusal
    });
  }

  ngOnDestroy(): void { this.sub?.unsubscribe(); }
}
