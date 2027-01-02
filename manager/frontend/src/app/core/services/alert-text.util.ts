// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { dayAndTime, shortTime } from '../../shared/time-text.util';
import { AdminNotification } from './notification.service';

/** A server link is used only as an in-app path: one leading slash, never `//` or a scheme. */
export function safeLink(link: string): string {
  return /^\/(?!\/)/.test(link) ? link : '/workers';
}

/** Whom or what an alert is about. Shown as an element of its own: anybody can choose a name that reads like a message. */
export function alertName(alert: AdminNotification): string {
  switch (alert.kind) {
    case 'user_pending':
    case 'sign_in_guessing': return alert.user_name;
    case 'disk_low': return 'Disk nearly full';
    case 'certificate_changed': return 'Certificate replaced';
    default: return alert.worker_name;
  }
}

/** What happened to it, without its name. */
export function alertDetail(alert: AdminNotification, now = new Date()): string {
  switch (alert.kind) {
    case 'worker_offline': return `offline since ${shortTime(alert.created_at, now)}`;
    case 'worker_online': return `back online since ${shortTime(alert.created_at, now)}`;
    case 'worker_pending': return 'waiting for approval';
    case 'user_pending': return 'asks for an account';
    case 'sign_in_guessing': return 'many wrong codes after the right password';
    case 'worker_renamed': return 'has a new name';
    // The manager wrote these sentences; they hold no name anybody can choose.
    case 'disk_low': return alert.message;
    case 'certificate_changed': return `${dayAndTime(alert.created_at, now)}: ${alert.message}`;
  }
}
