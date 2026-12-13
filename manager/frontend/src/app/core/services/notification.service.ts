// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { DOCUMENT } from '@angular/common';
import { Injectable, OnDestroy, inject, signal } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { EMPTY, Observable, Subscription, catchError, fromEvent, map, startWith, switchMap, timer } from 'rxjs';
import { components } from '../api-types';
import { environment } from '../../../environments/environment';

export type AdminNotification = components['schemas']['Notification'];
type Page = components['schemas']['PaginatedNotificationList'];

/** How often the unread count is asked for (WM-AL-5). */
export const UNREAD_POLL_MS = 30000;

/**
 * The admins' alerts (`/api/notifications/`, WM-AL-4, WM-AL-5). The unread count is polled every 30 s
 * while the tab is visible and not at all while it is hidden; `stop()` ends the polling.
 */
@Injectable({ providedIn: 'root' })
export class NotificationService implements OnDestroy {
  private readonly http = inject(HttpClient);
  private readonly document = inject(DOCUMENT);
  private readonly url = `${environment.apiBaseUrl}/notifications`;
  private sub?: Subscription;

  readonly unread = signal(0);

  start(): void {
    if (this.sub) return;
    const visible$ = fromEvent(this.document, 'visibilitychange').pipe(
      map(() => !this.document.hidden),
      startWith(!this.document.hidden),
    );
    this.sub = visible$.pipe(
      switchMap(visible => visible ? timer(0, UNREAD_POLL_MS) : EMPTY),
      switchMap(() => this.unreadCount().pipe(catchError(() => EMPTY))),
    ).subscribe(count => this.unread.set(count));
  }

  stop(): void {
    this.sub?.unsubscribe();
    this.sub = undefined;
  }

  ngOnDestroy(): void { this.stop(); }

  /** The newest alerts (one page of 50). */
  latest(): Observable<AdminNotification[]> {
    return this.http.get<Page>(`${this.url}/`).pipe(map(page => page.results));
  }

  /** Reads the count now and shows it. */
  refresh(): void {
    this.unreadCount().pipe(catchError(() => EMPTY)).subscribe(count => this.unread.set(count));
  }

  acknowledge(id: number): Observable<AdminNotification> {
    return this.http.post<AdminNotification>(`${this.url}/${id}/acknowledge/`, null);
  }

  acknowledgeAll(): Observable<{ acknowledged: number }> {
    return this.http.post<{ acknowledged: number }>(`${this.url}/acknowledge-all/`, null);
  }

  clearAll(): Observable<{ deleted: number }> {
    return this.http.post<{ deleted: number }>(`${this.url}/clear-all/`, null);
  }

  private unreadCount(): Observable<number> {
    return this.http.get<{ count: number }>(`${this.url}/unread-count/`).pipe(map(r => r.count));
  }
}
