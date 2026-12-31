// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { howText, spokenText } from '../../shared/project-card/project-card.util';
import { shot, version } from '../projects/sequence.fixtures';
import { job, render } from './project-page.fixtures';
import { formatTime, partName } from './part-text.util';
import { formatOf } from './picture-dialog.component';
import { prefillOf } from './render-again.util';
import { settingsOf } from './render-settings.component';
import { aboutText, actionText, besideText, factsOf, firstFailure, headline, splitActions } from './render-text.util';
import { BlenderRecord } from './top-render.data';

const NOW = new Date(2026, 5, 15, 14, 0);
const facts = (...args: Parameters<typeof factsOf>): Record<string, string> =>
  Object.fromEntries(factsOf(...args).map(({ label, value }) => [label, value]));

describe('The words of a render (#869)', () => {
  it('says what it is, how far it is and what is estimated', () => {
    expect(aboutText(render())).toBe('Animation, 240 frames');
    expect(aboutText(render({ kind: 'tiled', unit: 'tiles', total: 16 }))).toBe('Still image in 16 tiles');
    expect(aboutText(render({ kind: 'single', unit: 'image', total: 1 }))).toBe('Still image');
    expect(headline(render())).toBe('64% done');
    expect(headline(render({ state: 'paused' }))).toBe('Paused at 64%');
    expect(headline(render({ state: 'failed' }))).toBe('Failed');
    expect(headline(render({ kind: 'single', unit: 'image', done: 0, total: 1 }))).toBe('Rendering');
    expect(besideText(render(), false)).toBe('estimated 40 min left');
    expect(besideText(render({ state: 'paused' }), true)).toBe('project paused');
  });

  it('lists the facts and leaves out what is not known', () => {
    const started_at = new Date(2026, 5, 15, 8, 15).toISOString();
    expect(facts(render({ started_at, videos: 'building' }), null, NOW)).toEqual({
      Frames: '154 of 240', Started: 'today, 08:15', 'Render time': '1 h', Machines: 'Workstation 1', Priority: 'Normal',
      Video: 'made when done',
    });
    const waiting = facts(render({ started_at: null, machines: null, render_time_seconds: null }), null, NOW);
    expect(waiting['Created']).toBeDefined();
    expect(waiting['Started'] ?? waiting['Machines'] ?? waiting['Render time']).toBeUndefined();
  });

  it('counts failed parts beside a render that goes on, and names the sound of a sequence', () => {
    const sequence = facts(render({ kind: 'sequence', unit: 'shots', done: 4, total: 18, failed: 1 }), version({ sound_status: 'ERROR' }));
    expect(sequence).toEqual(jasmine.objectContaining({ Shots: '4 of 18', Failed: '1 shot', Sound: 'failed' }));
    expect(facts(render(), version({ sound: false }))['Sound']).toBeUndefined();
  });

  it('a render that is done says when pictures are missing, once', () => {
    const short = render({ state: 'done', done: 1, total: 2 });
    expect([headline(short), howText(short)]).toEqual(['Done, 1 of 2 frames', 'Done, 1 of 2 frames']);
    expect(headline(render({ state: 'done', done: 2, total: 2 }))).toBe('Done');
    expect(spokenText('Done, 1 of 2 frames', '1 of 2 frames', '', 'finished today')).toBe('Done, 1 of 2 frames, finished today');
  });

  it('why the first part failed while the render goes on: from the list, else from the shots', () => {
    const failing = render({ kind: 'sequence', failed: 1 });
    const shots = version({ shots: [shot(), shot({ name: 'sh050', status: 'ERROR', error_message: 'No memory.' })] });
    expect(firstFailure(failing, shots)).toBe('sh050: No memory.');
    expect(firstFailure({ ...failing, reason: 'sh020: Stopped.' }, shots)).toBe('sh020: Stopped.');
    expect([firstFailure(failing, null), firstFailure({ ...failing, state: 'failed' }, shots), firstFailure(render(), shots)])
      .toEqual(['', '', '']);
  });

  it('many machines are counted', () => {
    expect(facts(render({ machines: ['A', 'B', 'C', 'D', 'E'] }), null)['Machines']).toBe('A, B, C and 2 more');
  });

  it('offers only what the server allows: the usual steps first, delete last in the menu', () => {
    expect(splitActions(render({ actions: ['pause', 'delete', 'download', 'priority'] }), 2))
      .toEqual({ main: ['pause', 'download'], more: ['priority', 'delete'] });
    expect(splitActions(render({ state: 'failed', actions: ['retry_assembly', 'retry', 'delete'] }), 1))
      .toEqual({ main: ['retry'], more: ['retry_assembly', 'delete'] });
    expect(splitActions(render({ state: 'paused', actions: ['pause', 'resume'] }), 1).main).toEqual(['resume']);
    expect(splitActions(render({ actions: [] }), 2)).toEqual({ main: [], more: [] });
    expect(splitActions(render({ actions: ['pause', 'delete'] }), 0).more).toEqual(['pause', 'delete']);
  });

  it('a paused project: pausing or resuming one render is only in the menu', () => {
    expect(splitActions(render({ state: 'paused', actions: ['resume', 'download'] }), 1, true))
      .toEqual({ main: ['download'], more: ['resume'] });
  });

  it('a download before the end is of the frames so far', () => {
    expect(actionText('download', render())).toBe('Frames so far');
    expect(actionText('download', render({ state: 'done' }))).toBe('Download');
    expect(actionText('retry', render())).toBe('Try again');
  });
});

describe('The words of a part, a picture and the settings (#869)', () => {
  it('names a frame or tile by its number, and keeps a name it does not know', () => {
    expect(partName('Final_Frame_0003', 'Final')).toBe('Frame 3');
    expect(partName('Final_Frame_-012', 'Final')).toBe('Frame -12');
    expect(partName('Final_Tile_1_2', 'Final')).toBe('Tile 1, 2');
    expect(partName('Final_Frame_0003_Tile_0_1', 'Final')).toBe('Frame 3, tile 0, 1');
    expect(partName('<b>x</b>', 'Final')).toBe('<b>x</b>');
    expect(partName('Final', 'Final')).toBe('Final');
  });

  it('tells render times and image formats', () => {
    expect([formatTime(null), formatTime(0.2), formatTime(125)]).toEqual(['', '1 s', '2 min 5 s']);
    expect([formatOf('/media/a.exr?x=1'), formatOf('/media/a.TIF'), formatOf('/media/a')]).toEqual(['OPEN_EXR', 'TIFF', 'PNG']);
  });

  const animation = {
    ...job(), start_frame: 1, end_frame: 48, frame_step: 2, tiling_config: '2x2', frames: [], videos: [],
  } as unknown as BlenderRecord;
  const tiled = {
    ...job({ render_settings: {} }), tile_count_x: 4, tile_count_y: 2, final_resolution_x: 7680, final_resolution_y: 4320,
  } as unknown as BlenderRecord;

  it('lists the settings of a render', () => {
    const settings = Object.fromEntries(settingsOf(animation).map(({ label, value }) => [label, value]));
    expect(settings).toEqual(jasmine.objectContaining({
      Engine: 'Cycles', Device: 'graphics card', Samples: '64', Scale: '50%', Frames: '1 to 48, every 2',
      Tiles: '2 x 2 for each frame', Blender: '4.5.3',
    }));
    expect(settingsOf(tiled).find(fact => fact.label === 'Samples')?.value).toBe('as in the scene');
  });

  it('#437: a new render with the same settings starts from all of them, the Cycles feature set included', () => {
    const common = { renderEngine: 'CYCLES', renderDevice: 'GPU', featureSet: 'EXPERIMENTAL' };
    expect(prefillOf(job())).toEqual(jasmine.objectContaining({ ...common, renderType: 'single', frame: 3, samples: 64, resolutionPercentage: 50 }));
    expect(prefillOf(tiled)).toEqual(jasmine.objectContaining({ ...common, renderType: 'tiled', tilingConfig: '4x2', resolutionX: 7680, resolutionY: 4320 }));
    expect(prefillOf(animation)).toEqual(jasmine.objectContaining({ ...common, renderType: 'animation', startFrame: 1, endFrame: 48, frameStep: 2, animTilingConfig: '2x2' }));
  });
});
