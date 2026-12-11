// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Injectable, inject } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable } from 'rxjs';
import { environment } from '../../../environments/environment';

/** The list of plugin zips, `GET /api/unreal-plugin/` (the schema is a plain object, so typed by hand). */
export interface UnrealPluginList {
  version: string;
  engines: UnrealPluginEngine[];
}

export interface UnrealPluginEngine {
  engine: string;
  builds: UnrealPluginBuild[];
}

/** One zip per OS; a build that is not ready has null `file_name`, `size` and `sha256`. */
export interface UnrealPluginBuild {
  os: string;
  platform: string;
  ready: boolean;
  reason: 'not_built' | 'source_mismatch' | 'bad_build' | null;
  file_name: string | null;
  size: number | null;
  sha256: string | null;
}

export const UNREAL_PLUGIN_URL = `${environment.apiBaseUrl}/unreal-plugin/`;

/** The Unreal plugin zips (`unreal-plugin/`); the browser session is used. */
@Injectable({ providedIn: 'root' })
export class UnrealPluginService {
  private readonly http = inject(HttpClient);

  /** One request, no polling. */
  list(): Observable<UnrealPluginList> {
    return this.http.get<UnrealPluginList>(UNREAL_PLUGIN_URL);
  }

  /** The zip of an engine series and OS; linked as a plain `<a href download>`. */
  downloadUrl(engine: string, os: string): string {
    return `${UNREAL_PLUGIN_URL}${encodeURIComponent(engine)}/${encodeURIComponent(os)}/`;
  }
}
