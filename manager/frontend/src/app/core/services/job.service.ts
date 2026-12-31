// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Injectable, inject } from '@angular/core';
import { HttpClient, HttpParams } from '@angular/common/http';
import { Observable } from 'rxjs';
import { environment } from '../../../environments/environment';
import { JobAsset } from './asset.service';
import { CyclesFeatureSet } from './scene-info.types';
import { JobPriority, PriorityChanged, postPriority } from './priority.util';
import { MachineRow } from './unreal-measurement.model';
import { components } from '../api-types';

type JobApi = components['schemas']['Job'];

/** Why nothing says which card a started job ran on. */
export type RenderedOnUnknown = 'not_known' | 'not_recorded';

/** What the last finished try of a job wrote (#889): `GET jobs/<id>/last-output/`, for admins. */
export type JobLastOutput = components['schemas']['JobLastOutput'];

export interface EffectiveBlenderVersion {
  series: string;
  resolved_version: string;
}

export interface Job {
  id: number;
  name: string;
  asset: JobAsset;
  output_file_pattern: string;
  start_frame: number;
  end_frame: number;
  status: string;
  is_paused: boolean;
  /** PP-6: the job's project is paused; the job waits whatever its own pause flag says. */
  project_paused?: boolean;
  status_display: string;
  priority: JobPriority;
  assigned_worker: number | null;
  assigned_worker_hostname: string | null;
  assigned_worker_name: string | null;
  /** The card or cards of its last try, "2 x Radeon RX 7900 XT", or "Processor"; null for people who are not admins. */
  rendered_on: string | null;
  /** Set where a job that has started has no `rendered_on`. */
  rendered_on_unknown: RenderedOnUnknown | null;
  animation: number | null;
  tiled_job: string | null;
  animation_frame: number | null;
  /** Unreal pieces and audio jobs: their sequence version; null otherwise. */
  sequence_submission?: number | null;
  /** Which renderer runs the job; Blender jobs carry unreal_kind 'render' too. */
  renderer?: 'BLENDER' | 'UNREAL';
  /** Unreal job kind; pilots and shots jobs always run first and take no priority of their own. */
  unreal_kind?: 'render' | 'pilot' | 'audio' | 'shots';
  submitted_at: string;
  /** Poll order within a priority: when the job was made, or last queued again after a failure. */
  queued_at?: JobApi['queued_at'];
  /** Failed attempts while the job is not in ERROR. */
  retry_count?: JobApi['retry_count'];
  /** Names of the machines the job failed on, oldest first; null for a worker's own request. */
  failed_on?: JobApi['failed_on'];
  /** Why a queued job is not being picked up, or null. */
  routing_note?: JobApi['routing_note'];
  started_at: string | null;
  completed_at: string | null;
  blender_version: number | null;
  /** Null for Unreal jobs. */
  effective_blender_version: EffectiveBlenderVersion | null;
  render_engine: string;
  render_device: string;
  cycles_feature_set: string;
  render_settings: Record<string, unknown>;
  /** Not in lists; the page reads it through `lastOutput`. Null for people who are not admins. */
  last_output?: string | null;
  /** Failure reason. Backed by a non-null TextField, so '' (never null) when there is none. */
  error_message: string;
  render_time_seconds: number | null;
  output_file: string | null;
  thumbnail: string | null;
  /**
   * Unreal render and audio jobs on `GET /api/jobs/{id}/` only: every machine and card kind of
   * the job's key with its memory test state (FR-MT-U-1); null in lists and otherwise.
   */
  unreal_machines?: MachineRow[] | null;
}

export interface CreateJobRequest {
  name: string;
  asset_id: number;
  output_file_pattern: string;
  start_frame: number;
  end_frame: number;
  render_engine: string;
  render_device: string;
  /** Blender scenes SC-FM-3: 'SCENE' keeps the scene's own feature set. */
  cycles_feature_set?: CyclesFeatureSet;
  render_settings?: Record<string, unknown>;
  priority?: JobPriority;
}

@Injectable({ providedIn: 'root' })
export class JobService {
  private readonly http = inject(HttpClient);
  private readonly baseUrl = `${environment.apiBaseUrl}/jobs`;

  get(id: number): Observable<Job> {
    return this.http.get<Job>(`${this.baseUrl}/${id}/`);
  }

  lastOutput(id: number): Observable<JobLastOutput> {
    return this.http.get<JobLastOutput>(`${this.baseUrl}/${id}/last-output/`);
  }

  create(data: CreateJobRequest): Observable<Job> {
    return this.http.post<Job>(`${this.baseUrl}/`, data);
  }

  cancel(id: number): Observable<Job> {
    return this.http.post<Job>(`${this.baseUrl}/${id}/cancel/`, {});
  }

  requeue(id: number): Observable<Job> {
    return this.http.post<Job>(`${this.baseUrl}/${id}/requeue/`, {});
  }

  delete(id: number): Observable<void> {
    return this.http.delete<void>(`${this.baseUrl}/${id}/`);
  }

  pause(id: number): Observable<Job> {
    return this.http.post<Job>(`${this.baseUrl}/${id}/pause/`, {});
  }

  unpause(id: number): Observable<Job> {
    return this.http.post<Job>(`${this.baseUrl}/${id}/unpause/`, {});
  }

  setPriority(id: number, priority: JobPriority): Observable<PriorityChanged> {
    return postPriority(this.http, this.baseUrl, id, priority);
  }
}
