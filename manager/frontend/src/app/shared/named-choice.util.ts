// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

/** One entry of a choice above a list. */
export interface NamedChoice { value: string; label: string; }

/** `first`, then the names. The chosen one stays a choice while the names are read, and when it is not among them. */
export function withChosen(first: string, names: readonly NamedChoice[], chosen: string, unknown: string): NamedChoice[] {
  const missing = chosen && !names.some(({ value }) => value === chosen) ? [{ value: chosen, label: unknown }] : [];
  return [{ value: '', label: first }, ...missing, ...names];
}
