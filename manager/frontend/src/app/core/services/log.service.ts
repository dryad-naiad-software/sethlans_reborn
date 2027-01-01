// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { HttpClient, HttpErrorResponse } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { EMPTY, Observable, catchError, concat, defer, expand, map, of, switchMap, takeWhile, tap, throwError, timer } from 'rxjs';
import { environment } from '../../../environments/environment';
import { MachineLog, MachineLogRequest, ManagerLog } from './log.types';
import { PollErrorHandler, poll } from './polling.util';

/** How often an open page asks for newer lines; the manager takes no more from a machine. */
export const LOG_REFRESH_MS = 10_000;
/** How often the page looks whether the machine has answered. */
export const LOG_ANSWER_MS = 2_000;

/** What a refused request says about the machine, or null when it was refused for another reason. */
function refusedState(error: HttpErrorResponse): 'offline' | 'too_old' | null {
  const code: unknown = error.status === 409 ? error.error?.code : null;
  return code === 'offline' || code === 'too_old' ? code : null;
}

/** Reads the log of the manager, and asks machines for theirs. */
@Injectable({ providedIn: 'root' })
export class LogService {
  private readonly http = inject(HttpClient);
  /** When each machine may be asked again. */
  private readonly free = new Map<string, number>();

  /** The manager's log, again and again. */
  watchManager(onError: PollErrorHandler): Observable<ManagerLog> {
    return poll(() => this.http.get<ManagerLog>(`${environment.apiBaseUrl}/manager-log/`), onError, LOG_REFRESH_MS);
  }

  /**
   * The last copy of a machine's log, and each newer one: the machine is asked again and again.
   * `gone` ends it: the machine was removed. A value, since `onError` hears only the first of several failures.
   */
  watchMachine(uuid: string, onError: PollErrorHandler): Observable<MachineLog | 'gone'> {
    return poll(() => this.read(uuid).pipe(
      switchMap(log => log.state === 'none' || log.state === 'here' ? concat(of(log), this.ask(uuid, log)) : of(log)),
      expand(log => log.state === 'waiting' ? timer(LOG_ANSWER_MS).pipe(switchMap(() => this.read(uuid))) : EMPTY),
      catchError((error: HttpErrorResponse) => error.status === 404 ? of('gone' as const) : throwError(() => error)),
    ), onError, LOG_REFRESH_MS).pipe(takeWhile(log => log !== 'gone', true));
  }

  private read(uuid: string): Observable<MachineLog> {
    return this.http.get<MachineLog>(this.address(uuid));
  }

  /** Asks the machine as soon as it may be asked; answers the copy there is with what became of it. */
  private ask(uuid: string, log: MachineLog): Observable<MachineLog> {
    const freeIn = (ms: number): void => { this.free.set(uuid, Date.now() + ms); };
    const wait = (): number => {
      const ms = (this.free.get(uuid) ?? 0) - Date.now();
      // More than a round: the clock was set back. Waiting a whole round would not do, the next one would cut it off.
      return ms > LOG_REFRESH_MS ? 0 : Math.max(0, ms);
    };
    return defer(() => timer(wait())).pipe(
      switchMap(() => this.http.post<MachineLogRequest>(this.address(uuid), {})),
      tap(() => freeIn(LOG_REFRESH_MS)),
      map(request => ({ ...log, ...request })),
      catchError((error: HttpErrorResponse) => {
        const state = refusedState(error);
        if (state) return of({ ...log, state });
        if (error.status !== 429) return throwError(() => error);
        // Somebody else asked just now.
        freeIn(1000 * Math.min(10, Math.max(1, Number(error.headers.get('Retry-After')) || 0)));
        return this.ask(uuid, log);
      }),
    );
  }

  private address(uuid: string): string { return `${environment.apiBaseUrl}/heartbeat/${uuid}/log/`; }
}
