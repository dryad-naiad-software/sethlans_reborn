// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { HttpClient, HttpParams } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';
import { environment } from '../../../environments/environment';
import { JobPriority } from './priority.util';
import { CurrentRender } from './project.service';

/** What the caller may do with a render now; each is one route, which decides again when it is called. */
export type RenderAction =
  'pause' | 'resume' | 'cancel' | 'retry' | 'retry_assembly' | 'delete' | 'download' | 'priority';

export type RenderVideos = 'none' | 'building' | 'ready' | 'failed';

/** In pixels. */
export interface RenderSize {
  width: number;
  height: number;
}

/** A render of a project (#867): what its card shows, and what its page shows besides. */
export interface ProjectRender extends CurrentRender {
  submitted_at: string;
  /** Null before its first part started. */
  started_at: string | null;
  /** The time of all its finished parts added together. */
  render_time_seconds: number | null;
  priority: JobPriority;
  size: RenderSize | null;
  /** Null for people who are not admins. */
  machines: string[] | null;
  videos: RenderVideos;
  actions: RenderAction[];
  /** Why it failed, or why its video failed. */
  reason: string | null;
}

/** The current render first, then the newest. */
export interface ProjectRenders {
  /** How many the project has, those beyond the limit included. */
  count: number;
  results: ProjectRender[];
}

export interface RenderPicture {
  /** Null for a still image. */
  frame: number | null;
  /** A small preview; null for a format without one. */
  thumbnail: string | null;
  /** The picture in full size. */
  image: string | null;
}

/** A few finished pictures of a render, evenly chosen, in frame order; the first and the newest are always there. */
export interface RenderPictures {
  /** Frames; for a sequence the pieces it renders in, 0 while its shots are being read. */
  total: number;
  done: number;
  pictures: RenderPicture[];
}

/** The largest `limit` of the list. */
export const MAX_RENDERS = 1000;

@Injectable({ providedIn: 'root' })
export class ProjectRendersService {
  private readonly http = inject(HttpClient);

  list(projectId: string, limit: number): Observable<ProjectRenders> {
    return this.http.get<ProjectRenders>(this.url(projectId), { params: new HttpParams().set('limit', limit) });
  }

  pictures(projectId: string, render: Pick<ProjectRender, 'kind' | 'id'>, limit: number): Observable<RenderPictures> {
    return this.http.get<RenderPictures>(`${this.url(projectId)}${render.kind}/${render.id}/pictures/`,
      { params: new HttpParams().set('limit', limit) });
  }

  private url(projectId: string): string { return `${environment.apiBaseUrl}/projects/${projectId}/renders/`; }
}
