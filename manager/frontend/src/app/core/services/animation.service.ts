// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Injectable, inject } from '@angular/core';
import { HttpClient, HttpParams } from '@angular/common/http';
import { Observable } from 'rxjs';
import { environment } from '../../../environments/environment';
import { poll, PollErrorHandler } from './polling.util';
import { Project } from './project.service';
import { JobAsset } from './asset.service';
import { CyclesFeatureSet } from './scene-info.types';
import { EffectiveBlenderVersion } from './job.service';
import { JobPriority, PriorityChanged, postPriority } from './priority.util';

export interface AnimationFrame {
  id: number;
  frame_number: number;
  status: string;
  output_file: string | null;
  thumbnail: string | null;
  render_time_seconds: number | null;
  error_message?: string;
}

/** A whole fps, or an NTSC rate as its exact pair, e.g. [24000, 1001] (VO-RATE-1). */
export type VideoFramerate = number | readonly [number, number];

export interface VideoSettings {
  preset: string;
  container: string;
  codec: string;
  framerate: VideoFramerate;
  crf: number;
}

export type AnimationVideoStatus = 'PENDING' | 'ASSEMBLING' | 'DONE' | 'ERROR';

/** One video of an animation (VO-VID-1); an animation may have several. */
export interface AnimationVideo {
  id: number;
  animation: number;
  settings: VideoSettings;
  status: AnimationVideoStatus;
  error: string;
  /** The media URL (range requests work there): for playing. */
  file: string | null;
  created_at: string;
  completed_at: string | null;
  /** The attachment link, set only while the video is DONE. */
  download_url: string | null;
}

export interface Animation {
  id: number;
  name: string;
  status: string;
  priority: JobPriority;
  progress: string;
  total_frames: number;
  completed_frames: number;
  project: string;
  project_details: Project;
  asset: JobAsset;
  output_file_pattern: string;
  start_frame: number;
  end_frame: number;
  frame_step: number;
  blender_version: number | null;
  effective_blender_version: EffectiveBlenderVersion;
  render_engine: string;
  render_device: string;
  cycles_feature_set: string;
  render_settings: Record<string, unknown>;
  tiling_config: string;
  submitted_at: string;
  completed_at: string | null;
  total_render_time_seconds: number;
  thumbnail: string | null;
  frames: AnimationFrame[];
  videos: AnimationVideo[];
}

export interface CreateAnimationRequest {
  name: string;
  project: string;
  asset_id: number;
  output_file_pattern: string;
  start_frame: number;
  end_frame: number;
  frame_step: number;
  tiling_config: string;
  render_engine: string;
  render_device: string;
  /** Blender scenes SC-FM-3: 'SCENE' keeps the scene's own feature set. */
  cycles_feature_set?: CyclesFeatureSet;
  render_settings?: Record<string, unknown>;
  video_settings?: VideoSettings;
  priority?: JobPriority;
}

@Injectable({ providedIn: 'root' })
export class AnimationService {
  private readonly http = inject(HttpClient);
  private readonly baseUrl = `${environment.apiBaseUrl}/animations`;
  private readonly videosUrl = `${environment.apiBaseUrl}/animation-videos`;

  list(filters?: { project?: string }): Observable<Animation[]> {
    let params = new HttpParams();
    if (filters?.project) params = params.set('project', filters.project);
    return this.http.get<Animation[]>(`${this.baseUrl}/`, { params });
  }

  create(data: CreateAnimationRequest): Observable<Animation> {
    return this.http.post<Animation>(`${this.baseUrl}/`, data);
  }

  get(id: number): Observable<Animation> {
    return this.http.get<Animation>(`${this.baseUrl}/${id}/`);
  }

  setPriority(id: number, priority: JobPriority): Observable<PriorityChanged> {
    return postPriority(this.http, this.baseUrl, id, priority);
  }

  /** A plain link to the frames zip (session cookie, never a blob: VO-ZIP-5). */
  downloadUrl(id: number): string {
    return `${this.baseUrl}/${id}/download/`;
  }

  pause(id: number): Observable<{ paused: number }> {
    return this.http.post<{ paused: number }>(`${this.baseUrl}/${id}/pause/`, {});
  }

  unpause(id: number): Observable<{ unpaused: number }> {
    return this.http.post<{ unpaused: number }>(`${this.baseUrl}/${id}/unpause/`, {});
  }

  /** Ends what waits or renders; finished frames stay (409 {error} when nothing is open). */
  cancel(id: number): Observable<{ canceled: number }> {
    return this.http.post<{ canceled: number }>(`${this.baseUrl}/${id}/cancel/`, {});
  }

  requeue(id: number): Observable<{ requeued: number }> {
    return this.http.post<{ requeued: number }>(`${this.baseUrl}/${id}/requeue/`, {});
  }

  /** Admin only; answers once the assemblies have run again (409 {error} when none failed). */
  retryAssembly(id: number): Observable<{ retrying: number }> {
    return this.http.post<{ retrying: number }>(`${this.baseUrl}/${id}/retry-assembly/`, {});
  }

  delete(id: number): Observable<void> {
    return this.http.delete<void>(`${this.baseUrl}/${id}/`);
  }

  listVideos(animationId: number): Observable<AnimationVideo[]> {
    const params = new HttpParams().set('animation', animationId);
    return this.http.get<AnimationVideo[]>(`${this.videosUrl}/`, { params });
  }

  pollVideos(animationId: number, onError?: PollErrorHandler): Observable<AnimationVideo[]> {
    return poll(() => this.listVideos(animationId), onError);
  }

  /** "Make another video" of a DONE animation (VO-VID-5). */
  createVideo(animationId: number, videoSettings: VideoSettings): Observable<AnimationVideo> {
    return this.http.post<AnimationVideo>(`${this.videosUrl}/`, {
      animation: animationId, video_settings: videoSettings,
    });
  }

  retryVideo(videoId: number): Observable<AnimationVideo> {
    return this.http.post<AnimationVideo>(`${this.videosUrl}/${videoId}/retry/`, {});
  }

  deleteVideo(videoId: number): Observable<void> {
    return this.http.delete<void>(`${this.videosUrl}/${videoId}/`);
  }
}

const VIDEO_SETTINGS_CODES: Record<string, string> = {
  video_assembly_unavailable: 'The video part of Sethlans is still being fetched; try again in a moment.',
};

/**
 * The text of a refused video request: the server's `error`
 * (409 / 400), else its `video_settings` (or other field) messages.
 */
export function animationVideoErrorText(error: unknown, fallback: string): string {
  const body = (error as { error?: unknown } | null)?.error;
  if (!body || typeof body !== 'object') return fallback;
  const record = body as Record<string, unknown>;
  for (const key of ['error', 'detail']) {
    if (typeof record[key] === 'string') return record[key] as string;
  }
  const messages = Object.values(record).flatMap(v => (Array.isArray(v) ? v : [v]))
    .filter((m): m is string => typeof m === 'string')
    .map(m => VIDEO_SETTINGS_CODES[m] ?? m);
  return messages.length ? messages.join(' ') : fallback;
}
