// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Injectable, inject } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable } from 'rxjs';
import { components } from '../api-types';
import { environment } from '../../../environments/environment';

export type ManagerSummary = components['schemas']['ManagerSummaryResponse'];
export type RegenerateKeyResponse = components['schemas']['RegenerateKeyResponse'];

/** The "Add a machine" panel's data: the manager's address, certificate and enrollment key (WM-KEY-1, WM-KEY-2). */
@Injectable({ providedIn: 'root' })
export class ManagerSummaryService {
  private readonly http = inject(HttpClient);

  /** Admin session only; never cached by the server. */
  get(): Observable<ManagerSummary> {
    return this.http.get<ManagerSummary>(`${environment.apiBaseUrl}/manager/summary/`);
  }

  /** Rotates the key; `removePending` also removes the workers waiting for approval (WM-ADM-4). */
  regenerateKey(removePending: boolean): Observable<RegenerateKeyResponse> {
    return this.http.post<RegenerateKeyResponse>(
      `${environment.apiBaseUrl}/auth/regenerate_enrollment_key/`, { remove_pending: removePending },
    );
  }
}
