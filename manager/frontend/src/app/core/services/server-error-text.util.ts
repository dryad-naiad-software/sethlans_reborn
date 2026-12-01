// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

/**
 * The server's `error` text of a refused request (a body such as
 * 409 `{"error": "..."}`), else `fallback` when the body has no
 * non-empty `error` string.
 */
export function serverErrorText(err: unknown, fallback: string): string {
  const body = (err as { error?: unknown } | null)?.error;
  if (body === null || typeof body !== 'object') return fallback;
  const text = (body as { error?: unknown }).error;
  return typeof text === 'string' && text.trim() !== '' ? text : fallback;
}
