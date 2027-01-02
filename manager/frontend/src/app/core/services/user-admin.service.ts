// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Injectable, inject } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable } from 'rxjs';
import { components } from '../api-types';
import { environment } from '../../../environments/environment';

export type UserRow = components['schemas']['UserRow'];
export type CreateUserBody = components['schemas']['CreateUserRequest'];
export type ChangeUserBody = components['schemas']['PatchedChangeUserRequest'];
export type AccountSettings = components['schemas']['AccountSettingsResponse'];

/** The accounts an admin manages (`/api/users/`, `/api/account-settings/`; UR-MG, admin session only). */
@Injectable({ providedIn: 'root' })
export class UserAdminService {
  private readonly http = inject(HttpClient);
  private readonly users = `${environment.apiBaseUrl}/users`;
  private readonly settingsUrl = `${environment.apiBaseUrl}/account-settings/`;

  list(): Observable<UserRow[]> {
    return this.http.get<UserRow[]>(`${this.users}/`);
  }

  /** The account must change its password at its first sign-in. */
  create(body: CreateUserBody): Observable<UserRow> {
    return this.http.post<UserRow>(`${this.users}/`, body);
  }

  change(id: number, body: ChangeUserBody): Observable<UserRow> {
    return this.http.patch<UserRow>(`${this.users}/${id}/`, body);
  }

  approve(id: number): Observable<UserRow> {
    return this.http.post<UserRow>(`${this.users}/${id}/approve/`, null);
  }

  /** Deletes an account that is still pending (204). */
  reject(id: number): Observable<void> {
    return this.http.post<void>(`${this.users}/${id}/reject/`, null);
  }

  /** The account must change the password at its next sign-in; its computers are disconnected. */
  resetPassword(id: number, password: string): Observable<UserRow> {
    return this.http.post<UserRow>(`${this.users}/${id}/reset-password/`, { password });
  }

  /** Turns the phone code off: the password alone is enough then. The person is signed out everywhere. */
  turnOffPhoneCode(id: number): Observable<UserRow> {
    return this.http.post<UserRow>(`${this.users}/${id}/second-step-off/`, null);
  }

  /** Its projects move to the deleting admin; answers how many. */
  remove(id: number): Observable<{ moved_projects: number }> {
    return this.http.delete<{ moved_projects: number }>(`${this.users}/${id}/`);
  }

  settings(): Observable<AccountSettings> {
    return this.http.get<AccountSettings>(this.settingsUrl);
  }

  saveSettings(body: AccountSettings): Observable<AccountSettings> {
    return this.http.put<AccountSettings>(this.settingsUrl, body);
  }
}
