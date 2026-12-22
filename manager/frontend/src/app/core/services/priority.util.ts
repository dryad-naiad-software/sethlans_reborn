// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Observable } from 'rxjs';
import { HttpClient } from '@angular/common/http';
import { components } from '../api-types';

/** Poll order, highest first: 0 Low, 1 Normal (default), 2 High, 3 Urgent. */
export type JobPriority = 0 | 1 | 2 | 3;

export const DEFAULT_PRIORITY: JobPriority = 1;

export const PRIORITY_OPTIONS: ReadonlyArray<{ value: JobPriority; label: string }> = [
  { value: 0, label: 'Low' },
  { value: 1, label: 'Normal' },
  { value: 2, label: 'High' },
  { value: 3, label: 'Urgent' },
];

/** The answer of `POST .../priority/`: no resource body. */
export type PriorityChanged = components['schemas']['PriorityChanged'];

/** The highest priority a person (not an admin) may set: Normal. */
export const PERSON_MAX_PRIORITY: JobPriority = 1;

/** The choices a role may send: an admin all four, a person Low and Normal. */
export function priorityOptionsFor(isAdmin: boolean): ReadonlyArray<{ value: JobPriority; label: string }> {
  return isAdmin ? PRIORITY_OPTIONS : PRIORITY_OPTIONS.filter(o => o.value <= PERSON_MAX_PRIORITY);
}

/** Whether the priority action is offered: a person has none on work at High or Urgent. */
export function mayChangePriority(isAdmin: boolean, current: number | null | undefined): boolean {
  return isAdmin || (current ?? DEFAULT_PRIORITY) <= PERSON_MAX_PRIORITY;
}

/** The word shown for a priority; a missing value reads as Normal. */
export function priorityLabel(priority: number | null | undefined): string {
  return PRIORITY_OPTIONS.find(o => o.value === priority)?.label ?? 'Normal';
}

/** The create-request key: omitted for Normal, which the server assumes. */
export function priorityField(priority: number | null | undefined): { priority?: JobPriority } {
  return priority === 0 || priority === 2 || priority === 3 ? { priority } : {};
}

/** `POST <base>/<id>/priority/`. */
export function postPriority(
  http: HttpClient, baseUrl: string, id: number | string, priority: JobPriority,
): Observable<PriorityChanged> {
  return http.post<PriorityChanged>(`${baseUrl}/${id}/priority/`, { priority });
}
