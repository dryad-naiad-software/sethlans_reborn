// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

function plural(count: number, unit: string): string {
  return `${count} ${unit}${count === 1 ? '' : 's'}`;
}

/** "4 minutes", "3 hours", "2 days": a computer in a wrong time zone is not "180 minutes" off. */
function roughly(seconds: number): string {
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return plural(minutes, 'minute');
  const hours = Math.round(minutes / 60);
  return hours < 24 ? plural(hours, 'hour') : plural(Math.round(hours / 24), 'day');
}

/** Why a phone code that looks right may be wrong; '' while the two clocks are at most a minute apart. */
export function clockHint(secondsApart: number): string {
  const apart = Math.abs(secondsApart);
  return apart > 60
    ? `The clocks of this computer and the manager differ by about ${roughly(apart)}; that may be why.`
    : '';
}
