// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Injectable, inject } from '@angular/core';
import { Observable, catchError, forkJoin, map, of, switchMap } from 'rxjs';
import { JobService } from '../../core/services/job.service';
import { PollErrorHandler, poll } from '../../core/services/polling.util';
import { ProjectDetail, ProjectService } from '../../core/services/project.service';
import { WorkerService } from '../../core/services/worker.service';
import { Farm } from './machine-lines.util';

/** How many finished and failed projects Home shows. */
export const SHOWN_DONE = 4;
export const SHOWN_FAILED = 5;

export interface HomeProjects {
  /** Rendering or being put together. */
  active: ProjectDetail[];
  waiting: number;
  done: ProjectDetail[];
  /** One more than is shown when there are more. */
  failed: ProjectDetail[];
}

/** What Home shows, asked for as one so that a project never is in two sections, or in none. */
@Injectable({ providedIn: 'root' })
export class HomeDataService {
  private readonly projects = inject(ProjectService);
  private readonly workers = inject(WorkerService);
  private readonly jobs = inject(JobService);

  pollProjects(onError?: PollErrorHandler): Observable<HomeProjects> {
    const ordering = '-last_activity';
    return poll(() => forkJoin({
      open: this.projects.list({ states: ['rendering', 'assembling', 'waiting'], ordering }),
      done: this.projects.list({ states: ['done'], ordering, limit: SHOWN_DONE }),
      failed: this.projects.list({ states: ['failed'], ordering, limit: SHOWN_FAILED + 1 }),
    }).pipe(map(({ open, done, failed }) => {
      const active = open.filter(project => project.current_render?.state !== 'waiting');
      return { active, waiting: open.length - active.length, done, failed };
    })), onError);
  }

  /** Admins only. What the machines render takes a second request, made only while one renders. */
  pollFarm(): Observable<Farm> {
    return poll(() => this.workers.list().pipe(switchMap(workers => {
      const jobs = workers.some(worker => worker.status === 'RENDERING')
        ? this.jobs.list({ status: 'RENDERING' }).pipe(catchError(() => of([]))) : of([]);
      return jobs.pipe(map(running => ({ workers, running })));
    })));
  }
}
