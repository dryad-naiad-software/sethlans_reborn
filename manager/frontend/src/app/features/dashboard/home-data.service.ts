// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Injectable, inject } from '@angular/core';
import { Observable, forkJoin, map } from 'rxjs';
import { PollErrorHandler, poll } from '../../core/services/polling.util';
import { ProjectDetail, ProjectService } from '../../core/services/project.service';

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
}
