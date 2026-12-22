// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Injectable, inject } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable } from 'rxjs';
import { components } from '../api-types';
import { environment } from '../../../environments/environment';
import { poll, PollErrorHandler } from './polling.util';

export type FarmSummary = components['schemas']['FarmSummary'];

/** `GET farm-summary/`: counts for any person; no machine names. */
@Injectable({ providedIn: 'root' })
export class FarmSummaryService {
  private readonly http = inject(HttpClient);

  get(): Observable<FarmSummary> {
    return this.http.get<FarmSummary>(`${environment.apiBaseUrl}/farm-summary/`);
  }

  pollSummary(onError?: PollErrorHandler): Observable<FarmSummary> {
    return poll(() => this.get(), onError);
  }
}
