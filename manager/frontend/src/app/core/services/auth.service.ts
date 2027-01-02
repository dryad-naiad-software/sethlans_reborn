// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Injectable, inject, signal } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { BehaviorSubject, Observable, finalize, tap } from 'rxjs';
import { environment } from '../../../environments/environment';
import { components } from '../api-types';
import { dropAllDrafts } from './render-drafts.util';

export interface UserInfo {
  username: string;
  /** The role: an active admin that is not a worker agent. */
  is_admin: boolean;
  may_send_unreal: boolean;
  /** True until the own-password change; every other API route is refused meanwhile. */
  must_change_password: boolean;
  /** How this user's new projects start: step by step, or everything on one page. */
  new_project_mode?: components['schemas']['NewProjectModeEnum'];
}

/** The 400 field errors of `POST auth/password/`, or a coded refusal's `detail`. */
export interface PasswordError {
  detail?: string;
  current_password?: string[];
  new_password?: string[];
}

/** A refused password step; `second_step_required` also carries the manager's clock. */
export type SignInRefusal = components['schemas']['SignInRefusal'];
export type SignUpState = components['schemas']['SignUpStateResponse'];
export type SignUpRequest = components['schemas']['SignUpRequest'];
export type SignUpResult = components['schemas']['SignUpResultResponse'];

@Injectable({ providedIn: 'root' })
export class AuthService {
  private readonly http = inject(HttpClient);
  private readonly authUrl = `${environment.apiBaseUrl}/auth`;

  readonly isAuthenticated$ = new BehaviorSubject<boolean>(false);

  private reloading = false;
  private readonly currentUser = signal<UserInfo | null>(null);

  /**
   * The signed-in user. Reading it inside a template, `computed` or `effect`
   * follows later changes (a reload of `auth/user/` after a refusal).
   */
  get user(): UserInfo | null {
    return this.currentUser();
  }

  /** The role: an admin sees machines, owners and every priority. Follows later changes. */
  get isAdmin(): boolean {
    return this.currentUser()?.is_admin ?? false;
  }

  /** An admin always may send Unreal work; a person only with the tick. */
  get canSendUnreal(): boolean {
    const user = this.currentUser();
    return !!user && (user.is_admin || user.may_send_unreal);
  }

  fetchCsrfToken(): Observable<unknown> {
    return this.http.get(`${this.authUrl}/csrf/`);
  }

  /** Refused with 403 `second_step_required` when the password is right and a code is still missing. */
  login(username: string, password: string): Observable<UserInfo> {
    return this.signIn('login/', { username, password });
  }

  /** Finish a sign-in that asked for a code; `remember`: no code in this browser for 30 days. */
  secondStep(code: string, remember: boolean): Observable<UserInfo> {
    const body: components['schemas']['SecondStepSignInRequest'] = { code, remember };
    return this.signIn('login/second-step/', body);
  }

  private signIn(route: string, body: object): Observable<UserInfo> {
    return this.http.post<UserInfo>(`${this.authUrl}/${route}`, body).pipe(
      tap((user) => {
        this.currentUser.set(user);
        this.isAuthenticated$.next(true);
      })
    );
  }

  logout(): Observable<void> {
    return this.http.post<void>(`${this.authUrl}/logout/`, {}).pipe(
      tap(() => {
        dropAllDrafts();
        this.currentUser.set(null);
        this.isAuthenticated$.next(false);
      })
    );
  }

  getCurrentUser(): Observable<UserInfo> {
    return this.http.get<UserInfo>(`${this.authUrl}/user/`).pipe(
      tap((user) => {
        this.currentUser.set(user);
        this.isAuthenticated$.next(true);
      })
    );
  }

  /** Reload `auth/user/` in the background; calls made while one runs share it. */
  reloadUser(): void {
    if (this.reloading) {
      return;
    }
    this.reloading = true;
    this.getCurrentUser()
      .pipe(finalize(() => { this.reloading = false; }))
      .subscribe({ error: () => undefined });
  }

  /** Store how new projects start; the signed-in user follows once the manager has it. */
  setNewProjectMode(mode: components['schemas']['NewProjectModeEnum']): Observable<unknown> {
    return this.http.put(`${this.authUrl}/new-project-mode/`, { new_project_mode: mode }).pipe(
      tap(() => this.currentUser.update(user => user && { ...user, new_project_mode: mode }))
    );
  }

  /** Change the own password (204; the session stays). Reload the user afterwards. */
  changePassword(currentPassword: string, newPassword: string): Observable<void> {
    return this.http.post<void>(`${this.authUrl}/password/`, {
      current_password: currentPassword,
      new_password: newPassword,
    });
  }

  /** Whether the sign-up page is on, and whether a new account waits for an admin (anyone may ask). */
  signUpState(): Observable<SignUpState> {
    return this.http.get<SignUpState>(`${this.authUrl}/signup/`);
  }

  /** Ask for an account: 201 `{state: 'pending' | 'active'}`; it does not sign anyone in. */
  signUp(body: SignUpRequest): Observable<SignUpResult> {
    return this.http.post<SignUpResult>(`${this.authUrl}/signup/`, body);
  }

  setUnauthenticated(): void {
    this.currentUser.set(null);
    this.isAuthenticated$.next(false);
  }
}
