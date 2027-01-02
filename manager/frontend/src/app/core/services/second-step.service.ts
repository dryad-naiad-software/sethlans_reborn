// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable, map } from 'rxjs';
import { environment } from '../../../environments/environment';
import { components } from '../api-types';

type Schemas = components['schemas'];
export type SecondStepState = Schemas['SecondStepState'];
export type KnownComputer = Schemas['KnownComputerRow'];
export type PhoneSetUp = Schemas['SecondStepStartResponse'];

/** The phone code of the signed-in user. A wrong password or code is a 400 here: a 401 means signed out. */
@Injectable({ providedIn: 'root' })
export class SecondStepService {
  private readonly http = inject(HttpClient);
  private readonly url = `${environment.apiBaseUrl}/auth/second-step/`;

  state(): Observable<SecondStepState> {
    return this.http.get<SecondStepState>(this.url);
  }

  /** What the phone scans. Nothing changes until `confirm`. `code` only while the phone code is on. */
  start(password: string, code?: string): Observable<PhoneSetUp> {
    const body: Schemas['SecondStepStartRequest'] = code === undefined ? { password } : { password, code };
    return this.http.post<PhoneSetUp>(`${this.url}start/`, body);
  }

  /** Turns it on with the first code of the phone; answers the paper codes, this one time. */
  confirm(code: string): Observable<string[]> {
    return this.paperCodes('confirm/', { code });
  }

  /** New paper codes in place of the old ones, this one time. */
  newPaperCodes(password: string, code: string): Observable<string[]> {
    return this.paperCodes('backup-codes/', { password, code });
  }

  turnOff(password: string, code: string): Observable<unknown> {
    return this.http.post(`${this.url}off/`, { password, code });
  }

  /** Ask for the code again on one remembered computer. */
  forget(computer: KnownComputer): Observable<unknown> {
    return this.http.delete(`${this.url}computers/${computer.id}/`);
  }

  private paperCodes(route: string, body: object): Observable<string[]> {
    return this.http.post<Schemas['BackupCodesResponse']>(this.url + route, body).pipe(map(answer => answer.backup_codes));
  }
}
