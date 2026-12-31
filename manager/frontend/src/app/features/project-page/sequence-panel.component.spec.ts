// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatSnackBar } from '@angular/material/snack-bar';
import { AuthService } from '../../core/services/auth.service';
import { ADMIN_USER, AuthStub, PERSON_USER } from '../../core/services/auth.fixtures';
import { SequenceSubmission } from '../../core/services/sequence.types';
import { machineRow } from '../../shared/machine-row.fixtures';
import { ALL_DOWNLOADS, HOSTILE, NO_DOWNLOADS, shot, text, version } from '../projects/sequence.fixtures';
import { FakeApi, refusal } from './fake-api.fixtures';
import { SequencePanelComponent } from './sequence-panel.component';

describe('Shots, video and sound of a sequence (#869)', () => {
  let api: FakeApi;
  let fixture: ComponentFixture<SequencePanelComponent>;
  let changed: jasmine.Spy;
  let said: jasmine.Spy;

  function open(overrides: Partial<SequenceSubmission> = {}, user = ADMIN_USER): HTMLElement {
    api = new FakeApi({});
    TestBed.configureTestingModule({ providers: [api.provide(), { provide: AuthService, useValue: new AuthStub(user) }] });
    said = spyOn(TestBed.inject(MatSnackBar), 'open');
    fixture = TestBed.createComponent(SequencePanelComponent);
    fixture.componentRef.setInput('version', version({ shots: [shot()], ...overrides }));
    changed = jasmine.createSpy('changed');
    fixture.componentInstance.changed.subscribe(changed);
    fixture.detectChanges();
    return fixture.nativeElement;
  }
  const has = (page: HTMLElement, selector: string): boolean => page.querySelector(selector) !== null;

  it('shows each shot with its frames, state and downloads', () => {
    const page = open({ shots: [shot({ index: 2, name: 'sh020', start_frame: 48, end_frame: 96 })] });
    const row = page.querySelector('tr.shot')!;
    expect(text(row.querySelector('.shot-name'))).toBe('sh020');
    expect(text(row)).toContain('48 to 95');
    expect(text(row.querySelector('.shot-status'))).toBe('Done');
    const links = Array.from(row.querySelectorAll<HTMLAnchorElement>('a.download')).map(link => link.getAttribute('href'));
    expect(links).toEqual(['/api/sequence-submissions/7/shots/2/download-video/', '/api/sequence-submissions/7/shots/2/download-frames/']);
  });

  it('says that only part of it is done, and that it is being canceled', () => {
    expect(text(open({ status: 'PARTLY_DONE' }).querySelector('.status'))).toBe('Partly done');
    fixture.componentRef.setInput('version', version({ status: 'RENDERING', cancel_requested: true, shots: [] }));
    fixture.detectChanges();
    expect(text(fixture.nativeElement.querySelector('.status'))).toBe('Rendering (canceling)');
  });

  it('project and farm text is shown as text', () => {
    const page = open({
      error_message: HOSTILE, warnings: [HOSTILE], shots: [shot({ name: HOSTILE, status: 'ERROR', error_message: HOSTILE })],
    });
    for (const selector of ['.problem', '.warning', '.shot-name', '.shot-error']) {
      expect(text(page.querySelector(selector))).withContext(selector).toBe(HOSTILE);
    }
    expect(has(page, 'b') || has(page, 'img')).toBeFalse();
  });

  it('links only what can be downloaded', () => {
    expect(open({ downloads: ALL_DOWNLOADS, shots: [] }).querySelectorAll('.line a.download').length).toBe(4);
    fixture.componentRef.setInput('version', version({ downloads: NO_DOWNLOADS, shots: [] }));
    fixture.detectChanges();
    expect(has(fixture.nativeElement, 'a.download')).toBeFalse();
  });

  it('offers to make the sound or video again where one failed, a shot\'s own included, and posts it', () => {
    const page = open({
      video_settings: { preset: 'web_h264' },
      shots: [shot({ sound_status: 'ERROR', sound_error: 'The sound render failed.' }), shot({ index: 2, video_status: 'ERROR' })],
    });
    api.answers['sequence-submissions/7/retry-sound/'] = {};
    page.querySelector<HTMLButtonElement>('.retry-sound')!.click();
    expect(api.asked).toEqual(['POST sequence-submissions/7/retry-sound/']);
    expect(changed).toHaveBeenCalledTimes(1);
    api.answers['sequence-submissions/7/retry-video/'] = refusal(409, { error: 'No video failed.' });
    page.querySelector<HTMLButtonElement>('.retry-video')!.click();
    expect(said.calls.mostRecent().args[0]).toBe('No video failed.');
  });

  it('offers to put the sound into the video only where that is still to do', () => {
    expect(has(open({ merge_sound: false }), '.merge-sound')).toBeTrue();
    fixture.componentRef.setInput('version', version({ merge_sound: true, shots: [] }));
    fixture.detectChanges();
    expect(has(fixture.nativeElement, '.merge-sound')).toBeFalse();
  });

  it('tries a failed shot again, and asks for a new version of any shot', () => {
    const page = open({ shots: [shot({ index: 1 }), shot({ index: 2, name: 'sh020', status: 'ERROR' })] });
    const asked = jasmine.createSpy('newVersion');
    fixture.componentInstance.newVersion.subscribe(asked);
    expect(page.querySelectorAll('.rerender').length).toBe(1);
    api.answers['sequence-submissions/7/shots/2/rerender/'] = {};
    page.querySelector<HTMLButtonElement>('.rerender')!.click();
    expect(api.asked).toEqual(['POST sequence-submissions/7/shots/2/rerender/']);
    expect(changed).toHaveBeenCalled();
    page.querySelectorAll<HTMLButtonElement>('.new-version')[1].click();
    expect(asked).toHaveBeenCalledWith('sh020');
  });

  it('after "Try again" the focus goes to the next failed shot, after the last one to "New version"', () => {
    const page = open({ shots: [shot({ index: 1 }), shot({ index: 2, status: 'ERROR' }), shot({ index: 3, name: 'sh030', status: 'ERROR' })] });
    document.body.append(page);
    const answer = (...states: ('DONE' | 'RENDERING' | 'ERROR')[]): void => {
      fixture.componentRef.setInput('version', version({ shots: states.map((status, at) => shot({ index: at + 1, name: `sh0${at + 1}0`, status })) }));
      fixture.detectChanges();
      TestBed.tick();
    };
    page.querySelector<HTMLButtonElement>('.rerender')!.focus();
    answer('DONE', 'RENDERING', 'ERROR');
    expect(document.activeElement).toBe(page.querySelector('.rerender'));
    answer('DONE', 'RENDERING', 'RENDERING');
    expect(document.activeElement).toBe(page.querySelector('.new-version'));
  });

  it('when "Retry video" has done its work the focus stays in its line', () => {
    const page = open({ video_settings: { preset: 'web_h264' }, video_status: 'ERROR' });
    document.body.append(page);
    page.querySelector<HTMLButtonElement>('.retry-video')!.focus();
    fixture.componentRef.setInput('version', version({ video_settings: { preset: 'web_h264' }, video_status: 'ASSEMBLING' }));
    fixture.detectChanges();
    TestBed.tick();
    expect(document.activeElement).toBe(page.querySelector('.status'));
  });

  it('a person without the right to send Unreal work has the downloads but none of these actions', () => {
    const page = open({ video_status: 'ERROR', shots: [shot({ status: 'ERROR' })] }, PERSON_USER);
    for (const selector of ['.rerender', '.new-version', '.retry-video', '.merge-sound']) expect(has(page, selector)).withContext(selector).toBeFalse();
    expect(has(page, 'a.download')).toBeTrue();
  });

  it('shows the memory tests of the machines', () => {
    expect(text(open({ machines: [machineRow()] }).querySelector('app-machine-rows'))).toContain('render-01');
  });
});
