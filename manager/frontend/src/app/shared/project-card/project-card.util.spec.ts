// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { CurrentRender, ProjectDetail } from '../../core/services/project.service';
import { cardText } from './project-card.util';
import { projectRow } from './project-card.fixtures';

const NOW = new Date(2026, 5, 15, 14, 0);
const at = (day: number, hour: number, minute: number): string => new Date(2026, 5, day, hour, minute).toISOString();

describe('The words of a project card (#863)', () => {
  const cases: [string, Partial<CurrentRender>, Partial<ProjectDetail>, Partial<ReturnType<typeof cardText>>][] = [
    ['an animation with an estimate', { estimated_seconds_left: 2400 }, {},
      { about: 'Animation, 240 frames, Blender', state: 'Rendering', tone: 'run', note: 'estimated 40 min left', percent: 64 }],
    ['no estimate: nothing in its place', {}, {}, { state: 'Rendering', note: '' }],
    ['an Unreal sequence', { kind: 'sequence', unit: 'shots', done: 4, total: 18, estimated_seconds_left: 7200 }, { renderer: 'UNREAL' },
      { about: 'Sequence, 18 shots, Unreal', note: 'estimated 2 h left', percent: 22 }],
    ['a sequence whose shots are still being read', { kind: 'sequence', unit: 'shots', done: 0, total: 0 }, { renderer: 'UNREAL' },
      { about: 'Sequence, Unreal', percent: 0, progress: '' }],
    ['a finished image', { kind: 'single', unit: 'image', state: 'done', done: 1, total: 1, finished_at: at(15, 9, 12) }, {},
      { about: 'Still image, 1 image, Blender', state: 'Done', tone: 'go', note: 'finished 09:12', percent: 100 }],
    ['a done animation with deleted frames', { state: 'done', done: 100, finished_at: at(14, 9, 12) }, {},
      { note: 'finished yesterday', percent: 100 }],
    ['tiles being joined', { kind: 'tiled', unit: 'tiles', state: 'assembling', done: 16, total: 16 }, {},
      { about: 'Still image, 16 tiles, Blender', state: 'Being put together', tone: 'run', note: '', percent: 100 }],
    ['one failed frame', { state: 'failed', done: 239, failed: 1 }, {},
      { state: 'Failed', tone: 'bad', note: '1 frame failed', percent: 99 }],
    ['a render that lost a piece', { state: 'failed', done: 239 }, {}, { note: 'not finished' }],
    ['a paused project', { state: 'paused' }, { is_paused: true }, { state: 'Paused', tone: 'hold', note: 'project paused' }],
    ['a paused render or queue', { state: 'paused', done: 31, total: 1250 }, {}, { note: '31 of 1,250 frames' }],
    ['waiting', { state: 'waiting', done: 0 }, {}, { state: 'Waiting', tone: 'dim', note: '', percent: 0 }],
    ['canceled', { state: 'canceled', finished_at: at(1, 9, 0) }, {}, { state: 'Canceled', note: 'stopped Jun 1' }],
  ];
  for (const [what, render, project, expected] of cases) {
    it(`#863: ${what}`, () => {
      expect(cardText(projectRow('P', render, project), NOW)).toEqual(jasmine.objectContaining(expected));
    });
  }

  it('#863: a project without renders says so and has no progress', () => {
    expect(cardText(projectRow('P', null))).toEqual(jasmine.objectContaining(
      { about: 'Blender', state: 'No renders yet', percent: null, note: '' }));
  });
});
