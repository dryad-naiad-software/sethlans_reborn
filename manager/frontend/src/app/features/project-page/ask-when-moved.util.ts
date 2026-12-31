// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { EMPTY, Observable, catchError, defer, filter, switchMap, tap } from 'rxjs';

/**
 * Asks for something that belongs to `source` when its `key` differs from that of the last good answer, so an
 * unchanged render costs nothing at a refresh, and an answer that failed is asked for again at the next one.
 * A null key asks for nothing.
 */
export function askWhenMoved<S, T>(
  source: Observable<S>, key: (value: S) => string | null, ask: (value: S) => Observable<T>,
): Observable<T> {
  return defer(() => {
    let answered: string | null = null;
    return source.pipe(
      filter(value => key(value) !== answered),
      switchMap(value => {
        const now = key(value);
        return now === null ? EMPTY : ask(value).pipe(tap(() => { answered = now; }), catchError(() => EMPTY));
      }),
    );
  });
}
