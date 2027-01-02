// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { HttpErrorResponse, HttpResponse, provideHttpClient, withInterceptors } from '@angular/common/http';
import { EnvironmentProviders } from '@angular/core';
import { isObservable, map, of, throwError } from 'rxjs';

/** Answers for the paths below `/api/` (without a query), and a log of what was asked, as "GET jobs/?animation=1". */
export class FakeApi {
  readonly asked: string[] = [];
  /** A path that is missing answers 404; an Observable answers when it has something. */
  constructor(readonly answers: Record<string, unknown>) {}

  provide(): EnvironmentProviders {
    return provideHttpClient(withInterceptors([request => {
      const path = request.urlWithParams.replace(/^\/api\//, '');
      this.asked.push(`${request.method} ${path}`);
      const answer = this.answers[path] ?? this.answers[path.split('?')[0]];
      if (answer === undefined) return throwError(() => new HttpErrorResponse({ status: 404, error: { detail: 'Not found.' } }));
      if (answer instanceof HttpErrorResponse) return throwError(() => answer);
      if (isObservable(answer)) return answer.pipe(map(body => new HttpResponse({ status: 200, body })));
      return of(new HttpResponse({ status: 200, body: structuredClone(answer) }));
    }]));
  }

  /** What was asked since the last call. */
  since(): string[] { return this.asked.splice(0); }
}

export function refusal(status: number, error: unknown): HttpErrorResponse { return new HttpErrorResponse({ status, error }); }
