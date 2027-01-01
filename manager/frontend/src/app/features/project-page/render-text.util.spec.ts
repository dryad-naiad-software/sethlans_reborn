// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { TestBed } from '@angular/core/testing';
import { Job } from '../../core/services/job.service';
import { howText, spokenText } from '../../shared/project-card/project-card.util';
import { version } from '../projects/sequence.fixtures';
import { job, render } from './project-page.fixtures';
import { formatTime } from './part-text.util';
import { formatOf } from './picture-dialog.component';
import { prefillOf } from './render-again.util';
import { RenderSettingsComponent, settingsOf } from './render-settings.component';
import { aboutText, actionText, besideText, factsOf, headline, reasonText, splitActions } from './render-text.util';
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

  it('#902: the reason of a failed video is not taken for that of its render, and no count is said twice', () => {
    const reason = '7 of 60 frames failed. Frame 1: no camera.';
    expect(reasonText(render({ state: 'done', videos: 'failed', reason: 'FFmpeg failed.' }))).toBe('Video: FFmpeg failed.');
    expect(reasonText(render({ state: 'failed', reason }))).toBe(reason);
    expect(reasonText(render())).toBe('');
    expect(besideText(render({ state: 'failed', failed: 7, total: 60, reason }), false)).toBe('');
    expect(besideText(render({ state: 'failed', failed: 7, total: 60, reason: 'No camera.' }), false)).toBe('7 frames failed');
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

  const NO_MACHINE = { assigned_worker_name: null, assigned_worker_hostname: null };
  const machines: [string, Partial<Job>, string | undefined][] = [
    ['the card', { rendered_on: 'Radeon RX 7900 XT' }, 'Workstation 1, Radeon RX 7900 XT'],
    ['that the card was not recorded', { rendered_on_unknown: 'not_recorded' }, 'Workstation 1, card not recorded'],
    ['that the card is not known', { rendered_on_unknown: 'not_known' }, 'Workstation 1, card not known'],
    ['only the machine before it starts', {}, 'Workstation 1'],
    ['that the machine was removed', { ...NO_MACHINE, rendered_on: 'Radeon RX 7900 XT' }, 'removed machine, Radeon RX 7900 XT'],
    ['nothing of a removed machine without a card', { ...NO_MACHINE, rendered_on_unknown: 'not_recorded' }, undefined],
    ['nothing to a person', NO_MACHINE, undefined],
  ];
  for (const [what, patch, expected] of machines) {
    it(`#881: a single image says ${what}`, () => {
      expect(settingsOf(job(patch)).find(fact => fact.label === 'Machine')?.value).toBe(expected);
    });
  }

  it('#881: says why the card of an Eevee or Workbench image is not known, and only there', () => {
    const note = (patch: Partial<Job>): string => {
      const fixture = TestBed.createComponent(RenderSettingsComponent);
      fixture.componentRef.setInput('record', job(patch));
      fixture.detectChanges();
      return fixture.nativeElement.querySelector('.card-note')?.textContent ?? '';
    };
    for (const render_engine of ['BLENDER_EEVEE_NEXT', 'WORKBENCH']) {
      expect(note({ render_engine, rendered_on_unknown: 'not_known' })).toBe('Eevee and Workbench may use any card of the machine.');
    }
    expect(note({ rendered_on_unknown: 'not_known' })).toBe('');
    expect(note({ render_engine: 'WORKBENCH', rendered_on_unknown: 'not_recorded' })).toBe('');
  });

  it('#437: a new render with the same settings starts from all of them, the Cycles feature set included', () => {
    const common = { renderEngine: 'CYCLES', renderDevice: 'GPU', featureSet: 'EXPERIMENTAL' };
    expect(prefillOf(job())).toEqual(jasmine.objectContaining({ ...common, renderType: 'single', frame: 3, samples: 64, resolutionPercentage: 50 }));
    expect(prefillOf(tiled)).toEqual(jasmine.objectContaining({ ...common, renderType: 'tiled', tilingConfig: '4x2', resolutionX: 7680, resolutionY: 4320 }));
    expect(prefillOf(animation)).toEqual(jasmine.objectContaining({ ...common, renderType: 'animation', startFrame: 1, endFrame: 48, frameStep: 2, animTilingConfig: '2x2' }));
  });
});
