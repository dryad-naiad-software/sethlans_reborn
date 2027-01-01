// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ChangeDetectionStrategy, Component, computed, inject, input } from '@angular/core';
import { RouterLink } from '@angular/router';
import { alertDetail, alertName, safeLink } from '../../core/services/alert-text.util';
import { AuthService } from '../../core/services/auth.service';
import { AdminNotification, NotificationService } from '../../core/services/notification.service';
import { ProjectDetail } from '../../core/services/project.service';
import { otherOwner } from '../../shared/owner-text.util';
import { countText } from '../../shared/project-card/project-card.util';
import { SHOWN_FAILED } from './home-data.service';

/** So many alerts are listed; the bell has them all. */
export const SHOWN_ALERTS = 5;

/** What waits for a person: failed renders, and for admins the unread alerts. Each button goes to the place. */
@Component({
  selector: 'app-needs-a-look',
  standalone: true,
  imports: [RouterLink],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <ul class="panel" role="list">
      @for (project of shownFailed(); track project.id) {
        <li>
          <div>
            <div class="row-name">{{ project.name }}</div>
            <div class="row-more">{{ failure(project) }}@if (owner(project); as name) {<span class="owner">, by {{ name }}</span>}</div>
          </div>
          <a class="look" [routerLink]="['/projects', project.id]" [attr.aria-label]="'Look at ' + project.name">Look</a>
        </li>
      }
      @if (failed().length > shownFailed().length) {
        <li><a class="all-failed" routerLink="/projects" [queryParams]="{ state: 'failed' }">All failed projects</a></li>
      }
      @for (alert of shownAlerts(); track alert.id) {
        <li>
          <div>
            <div class="row-name">{{ alertName(alert) }}</div>
            <div class="row-more">{{ alertDetail(alert) }}@if (alert.previous_name) {, was <span>{{ alert.previous_name }}</span>}</div>
          </div>
          <a class="look" [routerLink]="link(alert)" (click)="read(alert)"
             [attr.aria-label]="'Look at ' + alertName(alert)">Look</a>
        </li>
      }
      @if (alerts().length > shownAlerts().length) {
        <li class="row-more">More under Alerts.</li>
      }
    </ul>
  `,
  styles: [`
    li { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
    li > div { min-width: 0; }
    .look {
      flex: none; padding: 4px 11px; border: 1px solid var(--ink); border-radius: 6px;
      color: var(--ink); font-size: 14px; font-weight: 600; text-decoration: none;
    }
    .look:hover { background: var(--track); }
    @media (pointer: coarse) { .look { padding: 11px 14px; } }
  `],
})
export class NeedsALookComponent {
  private readonly auth = inject(AuthService);
  private readonly notifications = inject(NotificationService);

  readonly failed = input.required<ProjectDetail[]>();
  readonly alerts = input.required<AdminNotification[]>();

  protected readonly shownFailed = computed(() => this.failed().slice(0, SHOWN_FAILED));
  protected readonly shownAlerts = computed(() => this.alerts().slice(0, SHOWN_ALERTS));
  protected readonly alertName = alertName;
  protected readonly alertDetail = alertDetail;

  /** "3 of 480 frames failed". */
  protected failure(project: ProjectDetail): string {
    const render = project.current_render;
    if (!render?.failed) return 'the render did not finish';
    if (render.total <= 1) return 'the render failed';
    return `${render.failed.toLocaleString('en-US')} of ${countText(render.total, render.unit)} failed`;
  }

  /** Two people may have a project of the same name. */
  protected owner(project: ProjectDetail): string | null { return otherOwner(project, this.auth); }

  protected link(alert: AdminNotification): string { return safeLink(alert.link); }

  /** Looking at an alert reads it, as in the bell's list; one that could not be marked stays unread. */
  protected read(alert: AdminNotification): void {
    this.notifications.acknowledge(alert.id).subscribe({
      next: () => this.notifications.refresh(), error: () => undefined,
    });
  }
}
