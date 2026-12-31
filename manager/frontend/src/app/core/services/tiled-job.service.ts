// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Injectable, inject } from '@angular/core';
import { HttpClient, HttpParams } from '@angular/common/http';
import { Observable } from 'rxjs';
import { environment } from '../../../environments/environment';
import { Project } from './project.service';
import { JobAsset } from './asset.service';
import { CyclesFeatureSet } from './scene-info.types';
import { EffectiveBlenderVersion } from './job.service';
import { JobPriority, PriorityChanged, postPriority } from './priority.util';

export interface TiledJob {
  id: string;
  name: string;
  status: string;
  priority: JobPriority;
  progress: string;
  total_tiles: number;
  completed_tiles: number;
  project: string;
  project_details: Project;
  asset: JobAsset;
  final_resolution_x: number;
  final_resolution_y: number;
  tile_count_x: number;
  tile_count_y: number;
  blender_version: number | null;
  effective_blender_version: EffectiveBlenderVersion;
  render_engine: string;
  render_device: string;
  cycles_feature_set: string;
  render_settings: Record<string, unknown>;
  submitted_at: string;
  completed_at: string | null;
  total_render_time_seconds: number;
  output_file: string | null;
  thumbnail: string | null;
  error_message?: string;
}

export interface CreateTiledJobRequest {
  name: string;
  project: string;
  asset_id: number;
  final_resolution_x: number;
  final_resolution_y: number;
  tile_count_x: number;
  tile_count_y: number;
  render_engine: string;
  render_device: string;
  /** Blender scenes SC-FM-3: 'SCENE' keeps the scene's own feature set. */
  cycles_feature_set?: CyclesFeatureSet;
  render_settings?: Record<string, unknown>;
  priority?: JobPriority;
}

@Injectable({ providedIn: 'root' })
export class TiledJobService {
  private readonly http = inject(HttpClient);
  private readonly baseUrl = `${environment.apiBaseUrl}/tiled-jobs`;

  list(filters?: { project?: string }): Observable<TiledJob[]> {
    let params = new HttpParams();
    if (filters?.project) params = params.set('project', filters.project);
    return this.http.get<TiledJob[]>(`${this.baseUrl}/`, { params });
  }

  create(data: CreateTiledJobRequest): Observable<TiledJob> {
    return this.http.post<TiledJob>(`${this.baseUrl}/`, data);
  }

  pause(id: string): Observable<{ paused: number }> {
    return this.http.post<{ paused: number }>(`${this.baseUrl}/${id}/pause/`, {});
  }

  unpause(id: string): Observable<{ unpaused: number }> {
    return this.http.post<{ unpaused: number }>(`${this.baseUrl}/${id}/unpause/`, {});
  }

  /** Ends what waits or renders; finished tiles stay (409 {error} when nothing is open). */
  cancel(id: string): Observable<{ canceled: number }> {
    return this.http.post<{ canceled: number }>(`${this.baseUrl}/${id}/cancel/`, {});
  }

  requeue(id: string): Observable<{ requeued: number }> {
    return this.http.post<{ requeued: number }>(`${this.baseUrl}/${id}/requeue/`, {});
  }

  /** Admin only; answers once the assemblies have run again (409 {error} when none failed). */
  retryAssembly(id: string): Observable<{ retrying: number }> {
    return this.http.post<{ retrying: number }>(`${this.baseUrl}/${id}/retry-assembly/`, {});
  }

  delete(id: string): Observable<void> {
    return this.http.delete<void>(`${this.baseUrl}/${id}/`);
  }

  get(id: string): Observable<TiledJob> {
    return this.http.get<TiledJob>(`${this.baseUrl}/${id}/`);
  }

  setPriority(id: string, priority: JobPriority): Observable<PriorityChanged> {
    return postPriority(this.http, this.baseUrl, id, priority);
  }
}
