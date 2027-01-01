// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

/** The words of a render on its project's page. */

import { ProjectRender, RenderAction } from '../../core/services/project-renders.service';
import { priorityLabel } from '../../core/services/priority.util';
import { ItemStatus, SequenceSubmission } from '../../core/services/sequence.types';
import { countText, howText, kindText, noteOf, percentOf, progressText, stateText } from '../../shared/project-card/project-card.util';
import { dayAndTime, spanText } from '../../shared/time-text.util';

/** "Animation, 240 frames", "Still image in 16 tiles", "Still image". */
export function aboutText({ kind, total, unit }: ProjectRender): string {
  if (!total || kind === 'single') return kindText(kind);
  return `${kindText(kind)}${kind === 'tiled' ? ' in ' : ', '}${countText(total, unit)}`;
}

export function sizeText({ size }: ProjectRender): string { return size ? `${size.width} x ${size.height}` : ''; }

/** What there is to say beside the headline; the count is among the facts, or in the reason. */
export function besideText(render: ProjectRender, projectPaused: boolean, now = new Date()): string {
  if (render.state === 'failed' && countsFailures(render.reason)) return '';
  return render.state === 'paused' && !projectPaused ? '' : noteOf(render, projectPaused, now);
}

/** "64% done" while it renders, "Paused at 64%", else only the state. */
export function headline(render: ProjectRender): string {
  if (render.total <= 1) return stateText(render.state);
  if (render.state === 'rendering') return `${percentOf(render)}% done`;
  return render.state === 'paused' && render.done ? `Paused at ${percentOf(render)}%` : howText(render);
}

/** Why it failed. A render that did not fail has a reason too when only its video failed, and says so. */
export function reasonText({ reason, state }: ProjectRender): string {
  return !reason || state === 'failed' ? reason ?? '' : `Video: ${reason}`;
}

/** A reason that begins with "7 of 60 frames failed" has said the count. */
export function countsFailures(reason: string | null): boolean { return /^[\d,]+ of [\d,]+ /.test(reason ?? ''); }

const STILL_RENDERS = ['rendering', 'waiting', 'paused'];

function videoText(render: ProjectRender): string {
  switch (render.videos) {
    case 'ready': return 'ready';
    case 'failed': return 'failed';
    case 'building': return STILL_RENDERS.includes(render.state) ? 'made when done' : 'being made';
    default: return '';
  }
}

/** How a video or a sound stands. */
export const ITEM_TEXTS: Record<NonNullable<ItemStatus>, string> = {
  PENDING: 'not ready yet', ASSEMBLING: 'being made', DONE: 'ready', ERROR: 'failed',
};

function soundText(version: SequenceSubmission | null): string {
  if (!version?.sound) return '';
  return ITEM_TEXTS[version.sound_status ?? 'PENDING'];
}

/** The first few names; the rest as a number. */
function machinesText(names: readonly string[]): string {
  return names.length <= 4 ? names.join(', ') : `${names.slice(0, 3).join(', ')} and ${names.length - 3} more`;
}

const UNITS: Record<ProjectRender['unit'], string> = { frames: 'Frames', tiles: 'Tiles', image: '', shots: 'Shots' };

export interface Fact { label: string; value: string; }

/** What is known of a render, one line each; a line with nothing to say is left out. */
export function factsOf(render: ProjectRender, version: SequenceSubmission | null, now = new Date()): Fact[] {
  const seconds = render.render_time_seconds;
  const facts: Fact[] = [
    { label: UNITS[render.unit], value: render.unit === 'image' ? '' : progressText(render).replace(/ \D+$/, '') },
    { label: 'Failed', value: render.failed && render.unit !== 'image' && render.state !== 'failed' ? countText(render.failed, render.unit) : '' },
    { label: 'Created', value: render.started_at ? '' : dayAndTime(render.submitted_at, now) },
    { label: 'Started', value: dayAndTime(render.started_at, now) },
    { label: 'Finished', value: render.state === 'done' ? dayAndTime(render.finished_at, now) : '' },
    { label: 'Render time', value: !seconds ? '' : seconds < 60 ? `${seconds} s` : spanText(seconds) },
    { label: 'Machines', value: machinesText(render.machines ?? []) },
    { label: 'Priority', value: priorityLabel(render.priority) },
    { label: 'Video', value: videoText(render) },
    { label: 'Sound', value: soundText(version) },
  ];
  return facts.filter(fact => fact.label && fact.value);
}

type Doable = Pick<ProjectRender, 'state' | 'kind' | 'actions'>;

export function actionText(action: RenderAction, { state, kind }: Doable): string {
  switch (action) {
    case 'pause': return 'Pause';
    case 'resume': return 'Resume';
    case 'cancel': return 'Cancel';
    case 'retry': return 'Try again';
    case 'retry_assembly': return 'Join the tiles again';
    case 'delete': return 'Delete';
    case 'priority': return 'Change priority';
    case 'download': return state === 'done' || kind === 'single' || kind === 'tiled' ? 'Download' : 'Frames so far';
  }
}

/** The usual next steps, the likeliest first; everything else is in the menu. */
const STEPS: RenderAction[] = ['pause', 'resume', 'retry', 'download'];
const STEPS_PAUSED: RenderAction[] = ['resume', 'retry', 'download'];

const IN_MENU: RenderAction[] = ['pause', 'resume', 'retry', 'retry_assembly', 'download', 'priority', 'cancel', 'delete'];

/**
 * At most `count` buttons, and the rest for the menu in a fixed order. While the whole project is paused,
 * pausing or resuming one render changes nothing to be seen, so that is only in the menu.
 */
export function splitActions(render: Doable, count: number, projectPaused = false): { main: RenderAction[]; more: RenderAction[] } {
  const steps = (render.state === 'paused' ? STEPS_PAUSED : STEPS)
    .filter(step => render.actions.includes(step) && !(projectPaused && (step === 'pause' || step === 'resume')));
  // Partly paused: one of both is enough as a button.
  const main = steps.filter(step => step !== 'resume' || !steps.includes('pause')).slice(0, count);
  return { main, more: IN_MENU.filter(action => render.actions.includes(action) && !main.includes(action)) };
}
