// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';
import { environment } from '../../../environments/environment';
import { components } from '../api-types';

export type SethlansShare = components['schemas']['SethlansShareResponse'];

/** The network folder that holds the Unreal projects (`/api/sethlans-share/`; setting it is for admins). */
@Injectable({ providedIn: 'root' })
export class SethlansShareService {
  private readonly http = inject(HttpClient);
  private readonly url = `${environment.apiBaseUrl}/sethlans-share/`;

  get(): Observable<SethlansShare> { return this.http.get<SethlansShare>(this.url); }

  /** An empty text removes the setting. The answer is the folder as the manager writes it. */
  set(folder: string): Observable<SethlansShare> {
    return this.http.put<SethlansShare>(this.url, { sethlans_share: folder });
  }
}
