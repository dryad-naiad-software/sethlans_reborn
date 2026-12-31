// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { RenderPicture, RenderPictures } from '../../core/services/project-renders.service';

/** So many places a strip has; fewer on a phone. */
export const STRIP_PLACES = 12;
export const STRIP_PLACES_PHONE = 6;

export interface Strip {
  pictures: RenderPicture[];
  /** Places for what is still to come. */
  empty: number;
}

export function samePicture(a: RenderPicture | null, b: RenderPicture | null): boolean { return a?.frame === b?.frame; }

/** The one that finished last: the picture the render itself shows, else the last in frame order. */
export function newestOf(pictures: readonly RenderPicture[], thumbnail: string | null): RenderPicture | null {
  return (thumbnail && pictures.find(picture => picture.thumbnail === thumbnail)) || (pictures.at(-1) ?? null);
}

/** `count` places evenly spread over `length`, the first and the last included. */
function spread(length: number, count: number): number[] {
  if (count >= length) return Array.from({ length }, (_, index) => index);
  if (count === 1) return [length - 1];
  return Array.from({ length: count }, (_, index) => Math.floor(index * (length - 1) / (count - 1)));
}

/**
 * The finished pictures fill the strip as far as the render has come, so the empty places show what is left.
 * The `kept` ones are always in it, the newest above all; a still image has no strip.
 */
export function stripOf(
  answer: RenderPictures, kept: readonly RenderPicture[], places: number,
): Strip {
  const { total, done } = answer;
  if (total <= 1 || !kept.length) return { pictures: [], empty: 0 };
  const size = Math.min(places, total);
  const missing = kept.filter((one, at) => !answer.pictures.some(picture => samePicture(picture, one))
    && kept.findIndex(other => samePicture(other, one)) === at);
  const pool = [...answer.pictures, ...missing].sort((a, b) => (a.frame ?? 0) - (b.frame ?? 0));
  const needed = pool.map((picture, index) => kept.some(one => samePicture(picture, one)) ? index : -1).filter(i => i >= 0);
  const share = done >= total ? size : Math.min(size - 1, Math.round(size * done / total));
  const taken = spread(pool.length, Math.min(pool.length, Math.max(needed.length, share, 1)));
  for (const index of needed) {
    if (taken.includes(index)) continue;
    const free = taken.filter(place => !needed.includes(place));
    const nearest = free.reduce((best, place) => Math.abs(place - index) < Math.abs(best - index) ? place : best);
    taken[taken.indexOf(nearest)] = index;
  }
  taken.sort((a, b) => a - b);
  return { pictures: taken.map(index => pool[index]), empty: done >= total ? 0 : Math.max(0, size - taken.length) };
}
