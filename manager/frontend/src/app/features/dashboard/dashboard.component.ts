// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, inject } from '@angular/core';
import { AuthService } from '../../core/services/auth.service';
import { DashboardStatsComponent } from './dashboard-stats.component';
import { EnrollmentKeyNoticeComponent } from './enrollment-key-notice.component';
import { FarmSummaryComponent } from './farm-summary.component';
import { UserProjectsComponent } from './user-projects.component';

/**
 * The dashboard follows the role, read live (UR-WEB-2): an admin sees the farm numbers
 * (`/api/stats/`); a person sees the farm summary and their own projects and never asks
 * for the stats.
 */
@Component({
  selector: 'app-dashboard',
  standalone: true,
  imports: [EnrollmentKeyNoticeComponent, DashboardStatsComponent, FarmSummaryComponent, UserProjectsComponent],
  template: `
    <h1>Dashboard</h1>
    <app-enrollment-key-notice />
    @if (auth.isAdmin) {
      <app-dashboard-stats />
    } @else {
      <app-farm-summary />
      <app-user-projects />
    }
  `,
})
export class DashboardComponent {
  protected readonly auth = inject(AuthService);
}
