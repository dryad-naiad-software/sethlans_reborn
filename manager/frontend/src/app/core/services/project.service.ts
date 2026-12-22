// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Injectable, inject } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable } from 'rxjs';
import { environment } from '../../../environments/environment';
import { poll, PollErrorHandler } from './polling.util';
import { SupportedVersion } from './supported-version.service';
import { UnrealMeasurementSummary } from './unreal-measurement.model';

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
 * Unreal measurement summary. Nested `project_details` rows are plain `Project`s.
 */
export interface ProjectDetail extends Project {
  /** Null for Blender projects. */
  unreal_measurement: UnrealMeasurementSummary | null;
}

@Injectable({ providedIn: 'root' })
export class ProjectService {
  private readonly http = inject(HttpClient);
  private readonly baseUrl = `${environment.apiBaseUrl}/projects`;

  list(): Observable<Project[]> {
    return this.http.get<Project[]>(`${this.baseUrl}/`);
  }

  pollList(onError?: PollErrorHandler): Observable<Project[]> {
    return poll(() => this.list(), onError);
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
