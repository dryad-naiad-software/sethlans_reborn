// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

/** Field errors of a 400: each key holds a list of sentences. */
export type FieldErrors = Record<string, string[] | undefined>;

function body(err: unknown): Record<string, unknown> {
  const raw = (err as { error?: unknown } | null)?.error;
  return raw !== null && typeof raw === 'object' ? raw as Record<string, unknown> : {};
}

/** Readable names for the field keys of a 400 (the server's keys are not for people). */
const FIELD_LABELS: Record<string, string> = {
  username: 'Username',
  password: 'Password',
  email: 'Email',
  user_scene_limit_gb: 'Scene limit',
  sethlans_share: 'Shared folder',
  series: 'Blender version',
};

/**
 * True for a 403. The interceptor already shows a 403's `detail` in a snackbar, so a page shows
 * nothing more for it and does not read its data again.
 */
export function isForbidden(err: unknown): boolean {
  return (err as { status?: unknown } | null)?.status === 403;
}

/** The plain sentence of a coded refusal (`{"code", "detail"}`), or `null` when there is none. */
export function refusalDetail(err: unknown): string | null {
  const detail = body(err)['detail'];
  return typeof detail === 'string' && detail.trim() !== '' ? detail : null;
}

/** The 400 field errors of a body (`{"password": ["..."]}`); keys without a list of texts are left out. */
export function fieldErrors(err: unknown): FieldErrors {
  const out: FieldErrors = {};
  for (const [key, value] of Object.entries(body(err))) {
    const texts = Array.isArray(value) ? value.filter((v): v is string => typeof v === 'string') : [];
    if (texts.length > 0) {
      out[key] = texts;
    }
  }
  return out;
}

/**
 * The text to show for a refused request: its `detail` or `error`, else its field errors joined as
 * "field: text", else `fallback`. Never a bare status text.
 */
export function refusalText(err: unknown, fallback: string): string {
  const detail = refusalDetail(err);
  if (detail) {
    return detail;
  }
  const error = body(err)['error'];
  if (typeof error === 'string' && error.trim() !== '') {
    return error;
  }
  const lines = Object.entries(fieldErrors(err)).map(([key, texts]) => `${FIELD_LABELS[key] ?? key}: ${(texts ?? []).join(' ')}`);
  return lines.length > 0 ? lines.join(' ') : fallback;
}
