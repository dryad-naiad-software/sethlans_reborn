// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Injectable, inject } from '@angular/core';
import { HttpClient, HttpEvent, HttpParams } from '@angular/common/http';
import { Observable } from 'rxjs';
import { environment } from '../../../environments/environment';
import { Project } from './project.service';
import { SceneInfo, SceneKind, SceneStatus } from './scene-info.types';

/**
 * A row of `/api/assets/` (`AssetSerializer`). The scene file itself
 * (`blend_file`) is write-only and never read back; the scene fields are
 * read-only (Blender scenes SC-AS-2).
 */
export interface Asset {
  id: number;
  name: string;
  source_type: 'blend_file' | 'shared_project';
  /** A zip scene: the chosen .blend inside it; '' for a .blend scene or before it is chosen. */
  blend_path: string;
  /** The uploaded file's base name; '' for Unreal assets. */
  file_name: string;
  scene_kind: SceneKind | '';
  scene_sha256: string;
  scene_size: number | null;
  /** A zip scene: the .blend files inside it, sorted. */
  blend_candidates: string[];
  scene_status: SceneStatus | '';
  /** The scene's own settings; null until a read succeeds. */
  scene_info: SceneInfo | null;
  /** Why the scene read failed; '' otherwise. */
  scene_error: string;
  archive_path: string;
  uproject_path: string;
  archive_sha256: string;
  overlay_path: string;
  overlay_sha256: string;
  created_at: string;
  /** The project's UUID. */
  project: string;
  project_details: Project;
}

/**
 * The asset of a job, tiled job or animation (`JobAssetSerializer`, SC-UP-9):
 * no scene settings and no file URL. Unreal assets also carry their delivery fields.
 */
export interface JobAsset {
  id: number;
  name: string;
  scene_kind: SceneKind | '';
  scene_sha256: string;
  scene_size: number | null;
  blend_path: string;
  source_type?: 'blend_file' | 'shared_project';
  archive_path?: string;
  uproject_path?: string;
  archive_sha256?: string;
  overlay_path?: string;
  overlay_sha256?: string;
  project_details?: Project;
}

@Injectable({ providedIn: 'root' })
export class AssetService {
  private readonly http = inject(HttpClient);
  private readonly baseUrl = `${environment.apiBaseUrl}/assets`;

  list(filters?: { project?: string }): Observable<Asset[]> {
    let params = new HttpParams();
    if (filters?.project) params = params.set('project', filters.project);
    return this.http.get<Asset[]>(`${this.baseUrl}/`, { params });
  }

  /** Whether a scene of `size` bytes may come; a refusal says why before anything is sent. */
  checkUpload(size: number): Observable<unknown> {
    return this.http.get(`${this.baseUrl}/upload-check/`, { params: { size } });
  }

  /** Upload a `.blend`, or a `.zip` holding one (SC-UP-1); the manager reads the scene before it answers. */
  upload(projectId: string, name: string, file: File): Observable<HttpEvent<Asset>> {
    const formData = new FormData();
    formData.append('project', projectId);
    formData.append('name', name);
    formData.append('blend_file', file);
    return this.http.post<Asset>(`${this.baseUrl}/`, formData, {
      reportProgress: true,
      observe: 'events',
    });
  }

  /** Choose the .blend of a zip scene; the manager reads it and returns the asset (SC-UP-5). */
  chooseBlend(id: number, blendPath: string): Observable<Asset> {
    return this.http.post<Asset>(`${this.baseUrl}/${id}/choose-blend/`, { blend_path: blendPath });
  }

  /** Read a `failed` scene again (SC-UP-5). */
  readScene(id: number): Observable<Asset> {
    return this.http.post<Asset>(`${this.baseUrl}/${id}/read-scene/`, {});
  }

  /** Let a version that stopped graphics cards go on (admins, #785); `detail` says what is left to do. */
  releaseHold(id: number): Observable<{ detail: string }> {
    return this.http.post<{ detail: string }>(`${this.baseUrl}/${id}/release-hold/`, {});
  }
}
