// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ClientKind, ClientToken } from '../../core/services/blender-client.service';

/** A pairing code lives 10 minutes on the manager (it is made at `expires_at` minus this). */
export const PAIRING_CODE_LIFETIME_MS = 10 * 60 * 1000;

/** While a code is shown, the connected computers reload this often. */
export const LIVE_RELOAD_MS = 5000;

/** The texts that follow the client kind on the Connect page and in the computers table. */
export interface ClientKindText {
  /** The editor's name, as in "Connect Blender". */
  label: string;
  /** The revoke confirm dialog's message for the computer `name`. */
  revokeMessage: (name: string) => string;
}

export const CLIENT_KIND_TEXT: Record<ClientKind, ClientKindText> = {
  blender: {
    label: 'Blender',
    revokeMessage: name => `Blender on ${name} will need a new code to send scenes.`,
  },
  unreal: {
    label: 'Unreal',
    revokeMessage: name => `Unreal on ${name} will need a new code to send work.`,
  },
};

export function isClientKind(value: unknown): value is ClientKind {
  return typeof value === 'string' && Object.prototype.hasOwnProperty.call(CLIENT_KIND_TEXT, value);
}

/**
 * The certificate fingerprint as shown by the add-on too: upper-case,
 * groups of 4 characters separated by spaces, 4 groups per line (a 64-hex
 * SHA-256 gives 4 lines).
 */
export function fingerprintLines(hex: string): string[] {
  const groups = hex.toUpperCase().match(/.{1,4}/g) ?? [];
  const lines: string[] = [];
  for (let i = 0; i < groups.length; i += 4) {
    lines.push(groups.slice(i, i + 4).join(' '));
  }
  return lines;
}

/** `m:ss` for a countdown; 0:00 once it has run out. */
export function formatCountdown(remainingMs: number): string {
  const seconds = Math.max(0, Math.ceil(remainingMs / 1000));
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
}

/** The computers that paired after the code was made (`created_at` at or after `sinceMs`). */
export function tokensNewerThan(rows: ClientToken[], sinceMs: number): ClientToken[] {
  return rows.filter(row => Date.parse(row.created_at) >= sinceMs);
}

/** The server's `detail` text of a refused request, else `fallback`. */
export function detailText(err: unknown, fallback: string): string {
  const body = (err as { error?: unknown } | null)?.error;
  if (body === null || typeof body !== 'object') return fallback;
  const text = (body as { detail?: unknown }).detail;
  return typeof text === 'string' && text.trim() !== '' ? text : fallback;
}

/** A zip's size: `N B`, `N.N KiB` or `N.N MiB`. */
export function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MiB`;
}

const OS_LABELS: Record<string, string> = { windows: 'Windows', linux: 'Linux', macos: 'macOS' };

/** The OS name for a build row; an unknown value is shown as sent. */
export function osLabel(os: string): string {
  return OS_LABELS[os] ?? os;
}
