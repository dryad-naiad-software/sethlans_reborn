// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

/**
 * The rows of a fresh answer in the order the page already shows them, so that a list ordered by
 * activity does not jump, and a focused row is not moved, at every refresh. Rows new to the page
 * go on top when the server has them above all shown ones, else to the end.
 */
export function keepOrder<T extends { id: string }>(shown: readonly T[], fresh: readonly T[]): T[] {
  const place = new Map(shown.map((row, index) => [row.id, index]));
  const known = fresh.filter(row => place.has(row.id)).sort((a, b) => place.get(a.id)! - place.get(b.id)!);
  const firstKnown = fresh.findIndex(row => place.has(row.id));
  const isNew = (row: T): boolean => !place.has(row.id);
  if (firstKnown < 0) return [...fresh];
  return [...fresh.slice(0, firstKnown), ...known, ...fresh.slice(firstKnown).filter(isNew)];
}
