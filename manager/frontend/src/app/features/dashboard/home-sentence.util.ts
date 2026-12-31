// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { HomeProjects } from './home-data.service';

function count(number: number, one: string, many: string): string {
  return `${number.toLocaleString('en-US')} ${number === 1 ? one : many}`;
}

/**
 * The sentence on top of Home: what renders and what waits. `machines` is how many machines render on
 * it; null when that is not known, or not all of them render for this person.
 */
export function homeSentence(projects: HomeProjects, isAdmin: boolean, machines: number | null): string {
  const joining = projects.active.filter(project => project.current_render?.state === 'assembling').length;
  const rendering = projects.active.length - joining;
  const parts: string[] = [];
  if (rendering) {
    const which = isAdmin ? count(rendering, 'project is', 'projects are')
      : `${rendering.toLocaleString('en-US')} of your projects ${rendering === 1 ? 'is' : 'are'}`;
    parts.push(`${which} rendering${machines ? ` on ${count(machines, 'machine', 'machines')}` : ''}.`);
  } else if (!joining) {
    parts.push('Nothing is rendering.');
  }
  if (joining) parts.push(`${count(joining, 'project is', 'projects are')} being put together.`);
  if (projects.waiting) {
    parts.push(projects.active.length ? `${count(projects.waiting, 'more is', 'more are')} waiting.`
      : `${count(projects.waiting, 'project is', 'projects are')} waiting.`);
  }
  return parts.join(' ');
}
