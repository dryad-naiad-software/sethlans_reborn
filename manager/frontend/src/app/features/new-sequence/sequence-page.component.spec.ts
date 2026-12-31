// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { TestBed } from '@angular/core/testing';
import { Subject, of, throwError } from 'rxjs';
import { PERSON_USER } from '../../core/services/auth.fixtures';
import { AuthService } from '../../core/services/auth.service';
import { SequenceDiscovery } from '../../core/services/sequence.types';
import { FakeApi } from '../project-page/fake-api.fixtures';
import { HOSTILE, discovery, text, version } from '../projects/sequence.fixtures';
import { keep, takeKept } from './sequence-draft.util';
import { PATHS, Page } from './sequence-page.harness.spec';

describe('A new sequence render (#880)', () => {
  let page: Page;

  beforeEach(() => { page = new Page(); });
  afterEach(() => sessionStorage.clear());

  it('starts with map, sequence and preset of the last version, the sound of the project, and sends them', async () => {
    await page.open();
    expect(page.find<HTMLInputElement>('input[name=map]').value).toBe(PATHS.map);
    await page.click('.start-render');
    expect(page.sent).toEqual({
      asset: 5, ...PATHS, frame_format: 'PNG', video_settings: null, sound: true, merge_sound: false, draft: null,
    });
    expect(page.navigate).toHaveBeenCalledWith(['/projects', 'unreal-uuid'], { replaceUrl: true });
  });

  it('takes them from the last reading of shots when nothing was rendered', async () => {
    page.sequences.list.and.returnValue(of([]));
    page.sequences.listDiscoveries.and.returnValue(of([discovery({ map: '/Game/Other.Other' })]));
    await page.open();
    expect(page.find<HTMLInputElement>('input[name=map]').value).toBe('/Game/Other.Other');
  });

  it('says that it waits for the shots, then lists them ticked, names as text', async () => {
    const answer = new Subject<SequenceDiscovery>();
    page.sequences.pollDiscovery.and.returnValue(answer);
    await page.open();
    await page.click('.read-shots');
    expect(page.sequences.discover).toHaveBeenCalledWith({ asset: 5, ...PATHS });
    expect(page.words).toContain('Waiting for a machine to read the shots');
    answer.next(discovery({ status: 'RUNNING' }));
    await page.settle();
    expect(page.words).toContain('A machine is reading the shots');
    answer.next(discovery({ shots: [{ index: 1, name: HOSTILE, start: 0, end: 10 }], warnings: [HOSTILE] }));
    await page.settle();
    expect(text(page.find('.shots'))).toContain(HOSTILE);
    expect(text(page.find('.discovery-warning'))).toBe(HOSTILE);
    expect(page.el.querySelector('.shots img, .discovery-warning img')).toBeNull();
  });

  it('says why the shots are not read while another reading is open', async () => {
    page.sequences.discover.and.returnValue(throwError(() => ({ error: {
      code: 'discovery_busy', detail: 'Another shot reading of yours is still open; try again when it is done.' } })));
    await page.open();
    await page.click('.read-shots');
    expect(text(page.find('.discovery-error'))).toContain('still open');
    expect(page.find<HTMLButtonElement>('.read-shots').disabled).toBeFalse();
  });

  it('forgets the shots when what was read changes', async () => {
    await page.open();
    await page.click('.read-shots');
    await page.choose('Ticked shots');
    await page.type('map', '/Game/Maps/Night.Night');
    expect(page.el.querySelector('.shots')).toBeNull();
    await page.click('.start-render');
    expect(page.sent.shots).toBeUndefined();
  });

  it('sends the ticked shots, video, merged sound and a draft', async () => {
    await page.open();
    await page.click('.read-shots');
    await page.choose('Ticked shots');
    await page.change('video');
    await page.video('Web (MP4/H.264)');
    await page.choose('Merge sound into the videos');
    await page.change('quality');
    await page.choose('Draft: quicker, lower quality');
    await page.choose('Motion blur off');
    expect(text(page.find('.start-render'))).toBe('Start rendering 2 shots');
    await page.click('.start-render');
    expect(page.sent).toEqual(jasmine.objectContaining({
      shots: ['sh010', 'sh020'], video_settings: { preset: 'web_h264' }, sound: true, merge_sound: true,
      draft: { motion_blur: false },
    }));
  });

  it('closes what the preset cannot make', async () => {
    page.sequences.pollDiscovery.and.returnValue(of(discovery({ preset_facts: {
      resolution: null, temporal_samples: 1, spatial_samples: 1, can_png: true, can_exr: false, can_sound: false } })));
    await page.open();
    await page.click('.read-shots');
    await page.change('size');
    await page.change('video');
    expect(page.words).toContain('The preset has no EXR output.');
    expect(page.words).toContain('The preset has no audio output.');
    await page.click('.start-render');
    expect(page.sent.sound).toBeFalse();
  });

  it('keeps every choice open when the preset facts are empty', async () => {
    page.sequences.pollDiscovery.and.returnValue(of(discovery({ preset_facts: {} })));
    await page.open();
    await page.click('.read-shots');
    await page.change('video');
    expect(page.words).not.toContain('The preset has no');
  });

  it('says what is still needed beside the start, and opens the group of a problem', async () => {
    await page.open();
    await page.click('.read-shots');
    await page.choose('Frame range');
    expect(text(page.find('.needs'))).toBe('Still needed: a first and a last frame.');
    await page.type('frameStart', '0');
    await page.type('frameEnd', '200');
    expect(text(page.find('.form-error'))).toBe('The frame range is outside the sequence (0-95).');
    expect(page.find<HTMLButtonElement>('.start-render').disabled).toBeTrue();
    await page.type('frameEnd', '95');
    expect(text(page.find('.needs'))).toBe('');
    expect(text(page.find('.start-render'))).toBe('Start rendering 96 frames');
    await page.change('size');
    await page.type('resolutionX', '1920');
    expect(text(page.find('.needs'))).toContain('both width and height');
  });

  it('puts a refusal at its field and opens its group, and stays on the page', async () => {
    page.sequences.create.and.returnValue(throwError(() => ({ error: { frame_format: ['No EXR node.'] } })));
    await page.open();
    await page.click('.start-render');
    expect(text(page.find('.refusal'))).toBe('Picture format: No EXR node.');
    expect(page.el.querySelector('.group-size fieldset')).not.toBeNull();
    page.sequences.create.and.returnValue(throwError(() => ({ error: { map: ['No such map.'] } })));
    await page.click('.start-render');
    expect(text(page.find('mat-error'))).toBe('No such map.');
    expect(page.navigate).not.toHaveBeenCalled();
  });

  it('a new version of one shot reads the shots at once and ticks only that one', async () => {
    await page.open({ version: '7', shot: 'sh020' });
    expect(page.sequences.get).toHaveBeenCalledWith(7);
    expect(page.sequences.list).not.toHaveBeenCalled();
    await page.click('.start-render');
    expect(page.sent.shots).toEqual(['sh020']);
  });

  it('offers a person Low and Normal only, an admin all four', async () => {
    await page.open();
    await page.change('machines');
    await page.click('app-priority-select .mat-mdc-select-trigger');
    expect(document.querySelectorAll('mat-option').length).toBe(4);
    Array.from(document.querySelectorAll<HTMLElement>('mat-option'))[3].click();
    await page.settle();
    await page.click('.start-render');
    expect(page.sent.priority).toBe(3);
    page.auth.user = PERSON_USER;
    await page.click('app-priority-select .mat-mdc-select-trigger');
    expect(Array.from(document.querySelectorAll('mat-option'), text)).toEqual(['Low', 'Normal']);
  });

  it('a reload restores what was entered', async () => {
    await page.open();
    await page.type('map', '/Game/Maps/Night.Night');
    page.fixture.componentInstance.keep();
    TestBed.resetTestingModule();
    await page.open();
    expect(page.find<HTMLInputElement>('input[name=map]').value).toBe('/Game/Maps/Night.Night');
  });

  it('drops the kept entries at sign-out and for another user', () => {
    const kept = { user: 'ana', from: '', values: {}, shots: [] };
    keep('p', kept);
    expect(takeKept('p', '', 'somebody else')).toBeNull();
    expect(takeKept('p', '', 'ana')).toBeNull();

    keep('p', kept);
    const api = new FakeApi({ 'auth/logout/': {} });
    TestBed.configureTestingModule({ providers: [api.provide()] });
    TestBed.inject(AuthService).logout().subscribe();
    expect(takeKept('p', '', 'ana')).toBeNull();
  });

  it('says so when the project has no Unreal project file', async () => {
    await page.open({}, []);
    expect(page.words).toContain('no Unreal project file yet');
  });
});
