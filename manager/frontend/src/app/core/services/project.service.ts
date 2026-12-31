// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Injectable, inject } from '@angular/core';
import { HttpClient, HttpParams } from '@angular/common/http';
import { Observable } from 'rxjs';
import { environment } from '../../../environments/environment';
import { poll, PollErrorHandler } from './polling.util';
import { SupportedVersion } from './supported-version.service';
import { UnrealMeasurementSummary } from './unreal-measurement.model';

export type RenderState = 'rendering' | 'waiting' | 'paused' | 'assembling' | 'failed' | 'canceled' | 'done';

/** The render a project's card shows (#859): the newest that renders, else the newest open one, else the last to end. */
export interface CurrentRender {
  kind: 'animation' | 'tiled' | 'single' | 'sequence';
  /** The id of that animation, tiled job, job or sequence submission, as text. */
  id: string;
  name: string;
  state: RenderState;
  /** Counted in `unit`, like `total` and `failed`; a done render can have fewer than all of them. */
  done: number;
  /** 0 while the shots of a sequence are still being read. */
  total: number;
  failed: number;
  unit: 'frames' | 'tiles' | 'image' | 'shots';
  thumbnail: string | null;
  estimated_seconds_left: number | null;
  finished_at: string | null;
}

export interface Project {
  id: string;
  name: string;
  renderer: 'BLENDER' | 'UNREAL';
  /** Null for Unreal projects. */
  blender_version: number | null;
  /** Null for Unreal projects (FR-MU-4: null details means Unreal). */
  blender_version_details: SupportedVersion | null;
  /** Unreal Engine build, e.g. '5.8.4-58902052'; '' for Blender projects. */
  engine_build: string;
  /** Unreal: render sound by default in a sequence submission (remembered per project). */
  unreal_sound?: boolean;
  created_at: string;
  /** While true none of the project's QUEUED jobs is offered to a worker (PP-1). */
  is_paused?: boolean;
  /** Admins only: the owner's username; the key is absent for anyone else. */
  owner_username?: string | null;
}

/**
 * A row of `/api/projects/` (`ProjectDetailSerializer`): a `Project` plus the
 * Unreal measurement summary and the project card. Nested `project_details` rows are plain `Project`s.
 */
export interface ProjectDetail extends Project {
  /** Null for Blender projects. */
  unreal_measurement: UnrealMeasurementSummary | null;
  /** The render that says how the project stands; null without renders. */
  current_render?: CurrentRender | null;
  /** How many renders the project has. */
  renders_total?: number;
  last_activity?: string;
}

/** What the project list may be asked for; the server searches, filters, orders and cuts it. */
export interface ProjectQuery {
  /** Only projects whose current render has one of these states; all when left out. */
  states?: readonly RenderState[];
  search?: string;
  ordering?: '-last_activity';
  /** At most this many; there are no pages, a longer list is asked for with a larger limit. */
  limit?: number;
}

/** The largest `limit` the server takes. */
export const MAX_PROJECTS = 10_000;

@Injectable({ providedIn: 'root' })
export class ProjectService {
  private readonly http = inject(HttpClient);
  private readonly baseUrl = `${environment.apiBaseUrl}/projects`;

  list(query: ProjectQuery = {}): Observable<ProjectDetail[]> {
    let params = new HttpParams();
    for (const state of query.states ?? []) params = params.append('state', state);
    if (query.search) params = params.set('search', query.search);
    if (query.ordering) params = params.set('ordering', query.ordering);
    if (query.limit) params = params.set('limit', query.limit);
    return this.http.get<ProjectDetail[]>(`${this.baseUrl}/`, { params });
  }

  pollList(query?: ProjectQuery, onError?: PollErrorHandler): Observable<ProjectDetail[]> {
    return poll(() => this.list(query), onError);
  }

  get(id: string): Observable<ProjectDetail> {
    return this.http.get<ProjectDetail>(`${this.baseUrl}/${id}/`);
  }

  pollDetail(id: string, onError?: PollErrorHandler): Observable<ProjectDetail> {
    return poll(() => this.get(id), onError);
  }

  create(data: { name: string; blender_version: number }): Observable<Project> {
    return this.http.post<Project>(`${this.baseUrl}/`, data);
  }

  /** Rename a project, or change the Blender version it renders with. */
  update(id: string, data: { name?: string; blender_version?: number }): Observable<Project> {
    return this.http.patch<Project>(`${this.baseUrl}/${id}/`, data);
  }

  delete(id: string): Observable<void> {
    return this.http.delete<void>(`${this.baseUrl}/${id}/`);
  }

  cancelAllJobs(id: string): Observable<{ canceled: number }> {
    return this.http.post<{ canceled: number }>(`${this.baseUrl}/${id}/cancel_all_jobs/`, {});
  }

  /** PP-2: stop offering the project's QUEUED jobs. 409 when it is already paused. */
  pauseProject(id: string): Observable<ProjectDetail> {
    return this.http.post<ProjectDetail>(`${this.baseUrl}/${id}/pause/`, {});
  }

  /** PP-2: offer the project's QUEUED jobs again. 409 when it is not paused. */
  unpauseProject(id: string): Observable<ProjectDetail> {
    return this.http.post<ProjectDetail>(`${this.baseUrl}/${id}/unpause/`, {});
  }
}
