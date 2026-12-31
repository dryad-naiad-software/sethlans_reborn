// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

/** The words and numbers of a project card. */

import { CurrentRender, ProjectDetail, RenderState } from '../../core/services/project.service';
import { shortTime, spanText } from '../time-text.util';

/** Names a colour token: the tone of a state. */
export type CardTone = 'run' | 'go' | 'hold' | 'bad' | 'dim';

export interface CardText {
  /** "Animation, 240 frames, Blender". */
  about: string;
  state: string;
  tone: CardTone;
  /** What there is to say beside the state; '' for nothing. */
  note: string;
  /** Finished share, 0 to 100; null for a project without renders. */
  percent: number | null;
  /** "154 of 240 frames"; '' while the count is not known. */
  progress: string;
}

const STATES: Record<RenderState, [string, CardTone]> = {
  rendering: ['Rendering', 'run'],
  waiting: ['Waiting', 'dim'],
  paused: ['Paused', 'hold'],
  assembling: ['Being put together', 'run'],
  failed: ['Failed', 'bad'],
  canceled: ['Canceled', 'dim'],
  done: ['Done', 'go'],
};

const KINDS: Record<CurrentRender['kind'], string> = {
  animation: 'Animation', tiled: 'Still image', single: 'Still image', sequence: 'Sequence',
};

export function stateText(state: RenderState): string { return STATES[state][0]; }

/** "Done", or "Done, 1 of 2 frames" when some are missing, for example because one was deleted. */
export function howText(render: CurrentRender): string {
  const text = stateText(render.state);
  return render.state === 'done' && render.done < render.total ? `${text}, ${progressText(render)}` : text;
}

/** The parts of what a screen reader says of the bar, without what an earlier one has said. */
export function spokenText(...parts: string[]): string {
  return parts.filter((part, index) => part && !parts.slice(0, index).some(earlier => earlier.includes(part))).join(', ');
}

export function stateTone(state: RenderState): CardTone { return STATES[state][1]; }

export function kindText(kind: CurrentRender['kind']): string { return KINDS[kind]; }

/** "1 frame", "240 frames"; the units of the API are plurals but for `image`. */
export function countText(count: number, unit: CurrentRender['unit']): string {
  const one = unit.replace(/s$/, '');
  return `${count.toLocaleString('en-US')} ${one}${count === 1 ? '' : 's'}`;
}

/** "154 of 240 frames"; '' while the shots of a sequence are still being read. */
export function progressText(render: CurrentRender): string {
  return render.total ? `${render.done.toLocaleString('en-US')} of ${countText(render.total, render.unit)}` : '';
}

export function percentOf(render: CurrentRender): number {
  if (render.state === 'done') return 100; // also when some frames were deleted
  return render.total ? Math.min(100, Math.floor(100 * render.done / render.total)) : 0;
}

function withTime(word: string, value: string | null, now: Date): string {
  const time = shortTime(value, now);
  return time && `${word} ${time}`;
}

/** What there is to say beside the state of a render; '' for nothing. */
export function noteOf(render: CurrentRender, projectPaused: boolean, now: Date): string {
  switch (render.state) {
    case 'rendering':
      return render.estimated_seconds_left === null ? '' : `estimated ${spanText(render.estimated_seconds_left)} left`;
    case 'paused': return projectPaused ? 'project paused' : progressText(render);
    case 'failed': return render.failed ? `${countText(render.failed, render.unit)} failed` : 'not finished';
    case 'done': return withTime('finished', render.finished_at, now);
    case 'canceled': return withTime('stopped', render.finished_at, now);
    default: return '';
  }
}

export function cardText(project: ProjectDetail, now = new Date()): CardText {
  const program = project.renderer === 'UNREAL' ? 'Unreal' : 'Blender';
  const render = project.current_render;
  if (!render) {
    return { about: program, state: 'No renders yet', tone: 'dim', note: '', percent: null, progress: '' };
  }
  const count = render.total ? [countText(render.total, render.unit)] : [];
  return {
    about: [kindText(render.kind), ...count, program].join(', '),
    state: howText(render), tone: stateTone(render.state),
    note: noteOf(render, project.is_paused === true, now), percent: percentOf(render), progress: progressText(render),
  };
}
