// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { HttpClient, HttpParams } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';
import { environment } from '../../../environments/environment';
import { RenderedOnUnknown } from './job.service';
import { JobPriority } from './priority.util';
import { CurrentRender, RenderState } from './project.service';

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
  /** "Frame 12: why": the first part that failed while the render still goes on; null once it has ended. */
  first_failure: string | null;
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
  /** The picture with at most 1280 pixels, made when it is asked for; null where there is none, as for EXR. */
  large: string | null;
}

/** A few finished pictures of a render, evenly chosen, in frame order; the first and the newest are always there. */
export interface RenderPictures {
  /** Frames; for a sequence the pieces it renders in, 0 while its shots are being read. */
  total: number;
  done: number;
  pictures: RenderPicture[];
}

/** One frame or tile; a frame whose finished tiles could not be joined is one too, with no job. */
export interface RenderPiece {
  id: string;
  /** For the routes of its `actions`. */
  job: number | null;
  /** "Frame 12", "Tile 1, 2" or "Frame 12, tile 1, 2". */
  name: string;
  state: RenderState;
  thumbnail: string | null;
  image: string | null;
  render_time_seconds: number | null;
  /** Earlier tries, for example "Retry 1 of 2". */
  attempt_note: string | null;
  reason: string | null;
  /** Null for people who are not admins. */
  machine: string | null;
  /** As in a job: its card or cards, or "Processor". */
  rendered_on: string | null;
  rendered_on_unknown: RenderedOnUnknown | null;
  actions: RenderAction[];
}

export interface RenderPieces {
  /** On all pages; of the failed ones when only those are asked for. */
  count: number;
  results: RenderPiece[];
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

  /** A page of the frames or tiles of an animation or tiled image. */
  pieces(projectId: string, render: Pick<ProjectRender, 'kind' | 'id'>, page: { limit: number; offset: number; failed: boolean }): Observable<RenderPieces> {
    const params = new HttpParams({ fromObject: { limit: page.limit, offset: page.offset, ...(page.failed ? { state: 'failed' } : {}) } });
    return this.http.get<RenderPieces>(`${this.url(projectId)}${render.kind}/${render.id}/pieces/`, { params });
  }

  private url(projectId: string): string { return `${environment.apiBaseUrl}/projects/${projectId}/renders/`; }
}
