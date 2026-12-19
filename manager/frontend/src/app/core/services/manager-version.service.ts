// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Injectable, inject } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable, catchError, map, of, shareReplay } from 'rxjs';
import { environment } from '../../../environments/environment';

/** The manager's own Sethlans version from `GET /api/health/` (FR-VC-5); read once and shared. */
@Injectable({ providedIn: 'root' })
export class ManagerVersionService {
  private readonly http = inject(HttpClient);
  private readonly version$: Observable<string> = this.http
    .get<{ version?: string }>(`${environment.apiBaseUrl}/health/`)
    .pipe(map(body => body.version ?? ''), catchError(() => of('')), shareReplay(1));

  /** The version, or '' when the call failed. */
  version(): Observable<string> { return this.version$; }
}
