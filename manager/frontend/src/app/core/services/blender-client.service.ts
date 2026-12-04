// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Injectable, inject } from '@angular/core';
import { HttpClient, HttpResponse } from '@angular/common/http';
import { Observable, map } from 'rxjs';
import { environment } from '../../../environments/environment';
import { components } from '../api-types';
import { poll, PollErrorHandler } from './polling.util';

/** The editor a client token belongs to (`client_kind`). */
export type ClientKind = components['schemas']['ClientKindEnum'];

/** One connected computer, a row of `GET /api/client-tokens/`. */
export type ClientToken = components['schemas']['ClientToken'];

/** 201 answer of `POST /api/client-pairing/`. */
export type PairingCode = components['schemas']['PairingCode'];

/** The add-on zip; linked as a plain `<a href download>`, never fetched into a Blob. */
export const BLENDER_ADDON_URL = `${environment.apiBaseUrl}/blender-addon/`;

/** The download's file name is `sethlans-<version>.zip`. */
const ADDON_FILE_NAME = /filename="sethlans-([^"]+)\.zip"/;

/**
 * Pairing codes, connected computers and the add-on download for the
 * editor plug-ins (`client-pairing/`, `client-tokens/`, `blender-addon/`).
 * Every call uses the browser session (the auth interceptor adds the CSRF
 * header to POST and DELETE).
 */
@Injectable({ providedIn: 'root' })
export class BlenderClientService {
  private readonly http = inject(HttpClient);
  private readonly apiBase = environment.apiBaseUrl;

  /** Make a pairing code for `clientKind`; voids the user's other unused code of that kind. */
  createCode(clientKind: ClientKind): Observable<PairingCode> {
    return this.http.post<PairingCode>(`${this.apiBase}/client-pairing/`, { client_kind: clientKind });
  }

  /** The connected computers of `clientKind` only, newest first (the manager's order). */
  listTokens(clientKind: ClientKind): Observable<ClientToken[]> {
    return this.http.get<ClientToken[]>(`${this.apiBase}/client-tokens/`).pipe(
      map(rows => rows.filter(row => row.client_kind === clientKind)),
    );
  }

  /** {@link listTokens} every `intervalMs` while the tab is visible (see `poll`). */
  pollTokens(clientKind: ClientKind, intervalMs: number, onError?: PollErrorHandler): Observable<ClientToken[]> {
    return poll(() => this.listTokens(clientKind), onError, intervalMs);
  }

  /** Revoke a connected computer (204); its token stops working at once. */
  revokeToken(id: number): Observable<void> {
    return this.http.delete<void>(`${this.apiBase}/client-tokens/${id}/`);
  }

  /**
   * The version of the add-on the manager offers, read from the download's
   * `Content-Disposition` file name with a `HEAD` request (no body is sent).
   * `null` when the answer has no `sethlans-<version>.zip` file name.
   */
  addonVersion(): Observable<string | null> {
    return this.http.head(BLENDER_ADDON_URL, { observe: 'response', responseType: 'text' }).pipe(
      map((response: HttpResponse<string>) => {
        const match = ADDON_FILE_NAME.exec(response.headers.get('Content-Disposition') ?? '');
        return match ? match[1] : null;
      }),
    );
  }
}
