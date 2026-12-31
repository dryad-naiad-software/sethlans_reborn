// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';
import { takeUntilDestroyed, toObservable, toSignal } from '@angular/core/rxjs-interop';
import { RouterLink } from '@angular/router';
import { MatButtonModule } from '@angular/material/button';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { EMPTY, Observable, Subject, catchError, map, of, startWith, switchMap } from 'rxjs';
import { AuthService } from '../../core/services/auth.service';
import { FarmSummaryService } from '../../core/services/farm-summary.service';
import { NotificationService, UNREAD_POLL_MS } from '../../core/services/notification.service';
import { poll } from '../../core/services/polling.util';
import { ViewportService } from '../../core/services/viewport.service';
import { keepOrder } from '../../shared/keep-order.util';
import { ProjectCardComponent } from '../../shared/project-card/project-card.component';
import { EnrollmentKeyNoticeComponent } from './enrollment-key-notice.component';
import { FarmSummaryComponent } from './farm-summary.component';
import { HomeDataService, HomeProjects } from './home-data.service';
import { homeSentence } from './home-sentence.util';
import { JustFinishedComponent } from './just-finished.component';
import { machineLines } from './machine-lines.util';
import { MachinesPanelComponent } from './machines-panel.component';
import { NeedsALookComponent } from './needs-a-look.component';

/**
 * Home: what renders now, what just finished and what needs a look. It follows the role live: admins also
 * see their alerts and machines, a person the farm summary, which names no machine.
 */
@Component({
  selector: 'app-dashboard',
  standalone: true,
  imports: [
    RouterLink, MatButtonModule, MatProgressSpinnerModule, EnrollmentKeyNoticeComponent, FarmSummaryComponent,
    JustFinishedComponent, MachinesPanelComponent, NeedsALookComponent, ProjectCardComponent,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './dashboard.component.html',
  styleUrl: './dashboard.component.scss',
})
export class DashboardComponent {
  private readonly auth = inject(AuthService);
  private readonly data = inject(HomeDataService);
  private readonly farm = inject(FarmSummaryService);
  private readonly notifications = inject(NotificationService);
  protected readonly viewport = inject(ViewportService);

  protected readonly isAdmin = computed(() => this.auth.isAdmin);
  protected readonly failed = signal(false);
  protected readonly projects = signal<HomeProjects | null>(null);
  private readonly refresh = new Subject<void>();

  /** The machines have a page of their own; a phone shows only how many render. */
  private readonly showsMachines = computed(() => this.isAdmin() && !this.viewport.phone());
  private readonly farmNow = this.during(this.showsMachines, () => this.data.pollFarm());
  protected readonly machines = computed(() => {
    const farm = this.farmNow();
    return farm && machineLines(farm, this.projects()?.active ?? []);
  });
  protected readonly summary = this.during(computed(() => !this.showsMachines()), () => this.farm.pollSummary());

  private readonly unread = computed(() => this.isAdmin() && this.notifications.unread() > 0);
  protected readonly alerts = this.during(this.unread, () => poll(() => this.notifications.latest().pipe(
    map(alerts => alerts.filter(alert => !alert.acknowledged)),
  ), undefined, UNREAD_POLL_MS));

  protected readonly sentence = computed(() => {
    const projects = this.projects();
    if (!projects) return '';
    const machines = this.machines()?.filter(machine => machine.rendering).length ?? this.summary()?.machines_busy;
    return homeSentence(projects, this.isAdmin(), this.isAdmin() ? machines ?? null : null);
  });

  constructor() {
    this.refresh.pipe(
      startWith(undefined),
      switchMap(() => this.data.pollProjects(() => this.failed.set(true))),
      takeUntilDestroyed(),
    ).subscribe({
      next: fresh => {
        this.failed.set(false);
        this.projects.update(shown => ({ ...fresh, active: keepOrder(shown?.active ?? [], fresh.active) }));
      },
      error: () => this.failed.set(true), // 401 or 403: the interceptor says why
    });
  }

  protected reload(): void { this.refresh.next(); }

  /** The latest answer of `source` while `wanted` holds, else null; a refusal ends it quietly. */
  private during<T>(wanted: () => boolean, source: () => Observable<T>) {
    return toSignal(toObservable(computed(wanted)).pipe(
      switchMap(yes => yes ? source().pipe(catchError(() => EMPTY)) : of(null)),
    ), { initialValue: null });
  }
}
