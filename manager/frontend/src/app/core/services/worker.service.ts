// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Injectable, inject } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable } from 'rxjs';
import { environment } from '../../../environments/environment';
import { poll, PollErrorHandler } from './polling.util';
import {
  CardChoiceBody, CardChoiceOutcome, CardChoiceRequest, CardChoiceSendResponse, CardStatus,
  DismissCardAlertResponse,
} from './worker-cards.model';
import { components } from '../api-types';

/** The answer of Run again (BM-15). */
type BenchmarkRerun = components['schemas']['BenchmarkRerun'];

/** One live device of a worker and its current benchmark row (BM-16). */
export type WorkerBenchmarkItem = components['schemas']['WorkerBenchmarkItem'];
export type WorkerRunningJob = Omit<components['schemas']['WorkerRunningJob'], 'piece' | 'thumbnail' | 'card_keys'> & {
  /** Which part of its render it is ("Frame 155"), or what else it does ("Memory test"). */
  piece?: string | null;
  /** The address of the newest finished picture of the same render. */
  thumbnail?: string | null;
  /** The keys of its graphics cards; [] on the processor, null when it is not known. */
  card_keys?: string[] | null;
};

/** The status the manager shows for a worker (WM-ST-5). */
export type WorkerStatus =
  'PENDING' | 'DISABLED' | 'OFFLINE' | 'PAUSED' | 'OUTSIDE_HOURS' | 'IN_USE' | 'RENDERING' | 'IDLE';

export interface Worker {
  id: number;
  /** Names the worker on the API (every per-worker route). */
  uuid: string;
  name: string;
  hostname: string;
  ip_address: string;
  status: WorkerStatus;
  approval: 'pending' | 'accepted';
  accepted_at: string | null;
  /** Username of the admin who accepted; `null` for the local worker (accepted by the manager). */
  accepted_by: string | null;
  /** The manager set this worker up itself (the local worker); read-only. */
  set_up_with_manager: boolean;
  disabled: boolean;
  disabled_at: string | null;
  disabled_by: string | null;
  offline_since: string | null;
  hold: string | null;
  first_seen: string;
  /** Source address of the enrollment (pending rows show it). */
  enroll_ip: string | null;
  /** Compare with the code on the worker before accepting; `null` without a token. */
  verify_code: string | null;
  cpu_name: string;
  gpu_name: string;
  os: string;
  /** The worker's Unreal report; `null` or absent when it sent none. */
  unreal_capabilities?: components['schemas']['WorkerUnrealCapabilities'] | null;
  ui_url: string | null;
  last_heartbeat: string;
  has_token: boolean;
  /** The worker's Sethlans version; '' when unknown. */
  software_version: string;
  /** Compared with the manager's version (FR-VC-4). */
  version_status: 'same' | 'different' | 'unknown';
  /** Self-reported graphics card report; `null` until the worker sent one. */
  card_status: CardStatus | null;
  /** Alert ids an admin dismissed that the worker still reports. */
  card_alert_dismissals: string[];
  /** Pending change request from the manager; `null` when none waits. */
  card_choice_request: CardChoiceRequest | null;
  /** Last outcome the worker reported for a change request; `null` before the first. */
  card_choice_outcome: CardChoiceOutcome | null;
  /** One item per live device (BM-16); `null` or absent when the answer does not carry it. */
  benchmark_display?: WorkerBenchmarkItem[] | null;
  /** What it works on now, `[]` when nothing runs; only the list has it, every other answer carries `null`. */
  running_jobs?: WorkerRunningJob[] | null;
}

@Injectable({ providedIn: 'root' })
export class WorkerService {
  private readonly http = inject(HttpClient);
  private readonly baseUrl = `${environment.apiBaseUrl}/heartbeat`;

  list(): Observable<Worker[]> {
    return this.http.get<Worker[]>(`${this.baseUrl}/`);
  }

  pollList(onError?: PollErrorHandler): Observable<Worker[]> {
    return poll(() => this.list(), onError);
  }

  get(uuid: string): Observable<Worker> {
    return this.http.get<Worker>(`${this.baseUrl}/${uuid}/`);
  }

  /**
   * Dismisses one card alert. The URL carries only the worker's uuid;
   * the alert id goes in the body.
   */
  dismissCardAlert(workerUuid: string, alertId: string): Observable<DismissCardAlertResponse> {
    return this.http.post<DismissCardAlertResponse>(
      `${this.baseUrl}/${workerUuid}/dismiss-card-alert/`, { alert_id: alertId },
    );
  }

  /** Sends a graphics card change (202 with the stored request); the worker answers in a heartbeat. */
  sendCardChoice(workerUuid: string, body: CardChoiceBody): Observable<CardChoiceSendResponse> {
    return this.http.post<CardChoiceSendResponse>(`${this.baseUrl}/${workerUuid}/card-choice/`, body);
  }

  /** Withdraws the pending change (204, no body). */
  withdrawCardChoice(workerUuid: string): Observable<void> {
    return this.http.delete<void>(`${this.baseUrl}/${workerUuid}/card-choice/`);
  }

  /** Accepts a pending worker (200 with the row). */
  accept(workerUuid: string, verifyCode: string): Observable<Worker> {
    return this.http.post<Worker>(`${this.baseUrl}/${workerUuid}/accept/`, { verify_code: verifyCode });
  }

  /** Gives the worker a new name (200 with the row; 400 bad name, 409 name taken). */
  rename(workerUuid: string, name: string): Observable<Worker> {
    return this.http.post<Worker>(`${this.baseUrl}/${workerUuid}/rename/`, { name });
  }

  /** Deletes the worker's token; it comes back pending when it enrolls again. */
  revokeToken(workerUuid: string): Observable<{ detail: string }> {
    return this.http.post<{ detail: string }>(`${this.baseUrl}/${workerUuid}/revoke_token/`, {});
  }

  /** Deletes the worker's token so it enrolls again; same outcome as Revoke, worded for the admin's intent. */
  forceReenroll(workerUuid: string): Observable<{ detail: string }> {
    return this.http.post<{ detail: string }>(`${this.baseUrl}/${workerUuid}/force_reenroll/`, {});
  }

  disable(workerUuid: string): Observable<Worker> {
    return this.http.post<Worker>(`${this.baseUrl}/${workerUuid}/disable/`, {});
  }

  enable(workerUuid: string): Observable<Worker> {
    return this.http.post<Worker>(`${this.baseUrl}/${workerUuid}/enable/`, {});
  }

  /** Run again (BM-15): every device of the worker is benchmarked anew. */
  rerunBenchmarks(workerUuid: string): Observable<BenchmarkRerun> {
    return this.http.post<BenchmarkRerun>(`${this.baseUrl}/${workerUuid}/rerun-benchmarks/`, {});
  }

  /** Removes the worker; its jobs go back to the queue (204, no body). */
  remove(workerUuid: string): Observable<void> {
    return this.http.delete<void>(`${this.baseUrl}/${workerUuid}/`);
  }
}
