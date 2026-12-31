// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { HttpClient, HttpParams } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { EMPTY, Observable } from 'rxjs';
import { environment } from '../../../environments/environment';
import { RenderedOnUnknown } from './job.service';
import { poll } from './polling.util';

/** `handed_back`: the machine gave it back or was lost, and it waited for another one. */
export type HistoryResult = 'done' | 'failed' | 'handed_back' | 'canceled';

/** One try of an image, frame, tile or sequence piece that ended (#885). The names are those of that time. */
export interface HistoryEntry {
  id: number;
  /** Null once the project is deleted. */
  project: string | null;
  project_name: string;
  render_kind: 'animation' | 'tiled' | 'single' | 'sequence';
  /** Null once the piece is deleted. */
  render: string | null;
  render_name: string;
  job: number | null;
  /** "Frame 12", "Tile 1, 2" or "Shots 3 to 5"; null for a single image. */
  piece: string | null;
  /** A small preview of what this try rendered; null when there is none, or none any more. */
  thumbnail: string | null;
  result: HistoryResult;
  /** For a failed try: whether it went back into the queue afterwards; null for the others. */
  tried_again: boolean | null;
  renderer: 'BLENDER' | 'UNREAL';
  started_at: string;
  ended_at: string;
  /** What the machine reported; null when it reported none. */
  render_time_seconds: number | null;
  /** Null for people who are not admins. */
  machine: string | null;
  rendered_on: string | null;
  rendered_on_unknown: RenderedOnUnknown | null;
}

/** A page of the history, the newest end first. */
export interface HistoryPage {
  /** The start of the period that was read; the next page is asked for with it. */
  since: string;
  kept_days: number;
  /** The `cursor` of the next page; null on the last one. */
  next: string | null;
  results: HistoryEntry[];
}

/** An empty value asks for everything; without `since` the server answers for the last 7 days. */
export interface HistoryQuery {
  since?: string;
  search?: string;
  project?: string;
  machine?: string;
  result?: string;
  cursor?: string;
  limit?: number;
}

/** How often a page looks whether something ended since it was read. */
export const LOOK_MS = 30_000;

@Injectable({ providedIn: 'root' })
export class RenderHistoryService {
  private readonly http = inject(HttpClient);

  list(query: HistoryQuery): Observable<HistoryPage> {
    let params = new HttpParams();
    for (const [name, value] of Object.entries(query)) if (value) params = params.set(name, value);
    return this.http.get<HistoryPage>(`${environment.apiBaseUrl}/render-history/`, { params });
  }

  /** Asks again and again for what `query` says at that moment; null asks for nothing this time. */
  look(query: () => HistoryQuery | null): Observable<HistoryPage> {
    return poll(() => {
      const wanted = query();
      return wanted ? this.list(wanted) : EMPTY;
    }, undefined, LOOK_MS);
  }
}
