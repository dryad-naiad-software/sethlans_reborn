// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

const CLOCK = new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit' });
const DAY = new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric' });
const DAY_AND_YEAR = new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric', year: 'numeric' });

/** A moment as short as it can be: "09:12" today, "yesterday", "Dec 12"; '' when it is missing or no time. */
export function shortTime(value: string | null | undefined, now = new Date()): string {
  const time = new Date(value ?? '');
  if (Number.isNaN(time.getTime())) return '';
  if (time.toDateString() === now.toDateString()) return CLOCK.format(time);
  const yesterday = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1);
  if (time.toDateString() === yesterday.toDateString()) return 'yesterday';
  return (time.getFullYear() === now.getFullYear() ? DAY : DAY_AND_YEAR).format(time);
}

/** A moment with its time: "today, 09:12", "yesterday, 22:02", "Dec 12, 09:12"; '' when it is missing or no time. */
export function dayAndTime(value: string | null | undefined, now = new Date()): string {
  const day = shortTime(value, now);
  if (!day) return '';
  const time = CLOCK.format(new Date(value!));
  return day === time ? `today, ${time}` : `${day}, ${time}`;
}

/** The day without its time, as far as the year is clear: "Feb 5"; '' when it is missing or no time. */
export function dayOnly(value: string | null | undefined): string {
  return format(DAY, value);
}

/** The day with its year: "Jan 5, 2027"; '' when it is missing or no time. */
export function dayAndYear(value: string | null | undefined): string {
  return format(DAY_AND_YEAR, value);
}

function format(by: Intl.DateTimeFormat, value: string | null | undefined): string {
  const time = new Date(value ?? '');
  return Number.isNaN(time.getTime()) ? '' : by.format(time);
}

/** A time span in words, rounded: "1 min", "40 min", "1 h 20 min", "14 h", "3 days". */
export function spanText(seconds: number): string {
  const minutes = Math.max(1, Math.round(seconds / 60));
  if (minutes < 60) return `${minutes} min`;
  if (minutes < 600) return minutes % 60 ? `${Math.floor(minutes / 60)} h ${minutes % 60} min` : `${minutes / 60} h`;
  const hours = Math.round(minutes / 60);
  return hours < 48 ? `${hours} h` : `${Math.round(hours / 24)} days`;
}
