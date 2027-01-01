// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Clipboard } from '@angular/cdk/clipboard';
import { Type } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { AuthService } from '../../core/services/auth.service';
import { ADMIN_USER, AuthStub, PERSON_USER } from '../../core/services/auth.fixtures';
import { JobLastOutput } from '../../core/services/job.service';
import { logFileName } from '../../shared/log-file.util';
import { shot, version } from '../projects/sequence.fixtures';
import { FakeApi, refusal } from './fake-api.fixtures';
import { failedPiece, piece, render } from './project-page.fixtures';
import { RenderFactsComponent } from './render-facts.component';
import { RenderPartsComponent } from './render-parts.component';
import { SequenceShotsComponent } from './sequence-shots.component';

const HOSTILE = '<img src=x onerror="window.__xss=1">';
const LOG: JobLastOutput = { renderer: 'BLENDER', machine: 'Workstation 1', attempt: 2, cut: true, text: 'Fra:1\nError: no camera\n' };
const PIECES = 'projects/p1/renders/animation/1/pieces/';
const FAILED = { state: 'failed', kind: 'single', id: '77', name: 'Still' } as const;

describe('Show log at a failed frame (#889)', () => {
  let api: FakeApi;
  let fixture: ComponentFixture<unknown>;

  function open<T>(component: Type<T>, inputs: Record<string, unknown>, answers: Record<string, unknown>, user = ADMIN_USER): HTMLElement {
    api = new FakeApi(answers);
    TestBed.configureTestingModule({ providers: [api.provide(), { provide: AuthService, useValue: new AuthStub(user) }] });
    fixture = TestBed.createComponent(component);
    for (const [name, value] of Object.entries(inputs)) fixture.componentRef.setInput(name, value);
    document.body.append(fixture.nativeElement);
    settle();
    return fixture.nativeElement;
  }
  function settle(): void {
    for (let i = 0; i < 3; i++) {
      fixture.detectChanges();
      TestBed.tick();
    }
  }
  const single = (answer: unknown, user = ADMIN_USER): HTMLElement =>
    open(RenderFactsComponent, { render: render(FAILED), projectId: 'p1' }, { 'jobs/77/last-output/': answer }, user);
  const dialog = (): HTMLElement => document.querySelector('mat-dialog-container')!;
  function show(page: HTMLElement): HTMLElement {
    page.querySelector<HTMLButtonElement>('.show-log')!.click();
    settle();
    return dialog();
  }

  it('a failed frame has it, a finished one and one whose tiles could not be joined do not', () => {
    const page = open(RenderPartsComponent, { render: render({ state: 'failed' }), projectId: 'p1' }, {
      [PIECES]: { count: 3, results: [piece(1), failedPiece(2, { job: 42 }), failedPiece(3, { id: 'frame-9', job: null })] },
      'jobs/42/last-output/': LOG,
    });
    const buttons = Array.from(page.querySelectorAll('.show-log')).map(button => button.getAttribute('aria-label'));
    expect(buttons).toEqual(['Show log: Frame 2']);
    api.since();
    expect(show(page).querySelector('h2')!.textContent).toBe('Log of Final, frame 2');
    expect(api.since()).toEqual(['GET jobs/42/last-output/']);
  });

  it('says what the text is, which machine and which try it comes from, and that only the end was kept', () => {
    const box = show(single(LOG));
    expect(box.querySelector('.about')!.textContent).toBe("Blender's output from Workstation 1, try 2, only its end.");
    expect(box.querySelector('pre')!.textContent).toBe(LOG.text);
  });

  it('a failed shot opens the summary of its failed piece and says where the full log is', () => {
    const shots = [shot({ status: 'ERROR', error_message: 'Crashed.', failed_piece: 9 }), shot({ index: 2, name: 'sh020' })];
    const page = open(SequenceShotsComponent, { version: version({ shots }) },
      { 'jobs/9/last-output/': { ...LOG, renderer: 'UNREAL', attempt: 1, cut: false, text: 'render_exit=3' } });
    expect(page.querySelectorAll('.show-log').length).toBe(1);
    expect(show(page).querySelector('.about')!.textContent)
      .toBe('Summary of the render from Workstation 1, try 1. The full log of Unreal is only on the machine Workstation 1.');
  });

  it('is not offered to a person who is not an admin, nor before the render failed', () => {
    expect(single(LOG, PERSON_USER).querySelector('.show-log')).toBeNull();
    (TestBed.inject(AuthService) as unknown as AuthStub).user = ADMIN_USER;
    fixture.componentRef.setInput('render', render({ ...FAILED, state: 'rendering' }));
    settle();
    expect(fixture.nativeElement.querySelector('.show-log')).toBeNull();
  });

  it('shows the text as text and is scrolled to its end', () => {
    const lines = show(single({ ...LOG, text: 'line\n'.repeat(500) + HOSTILE })).querySelector('pre')!;
    expect(lines.textContent).toContain(HOSTILE);
    expect(dialog().querySelector('img')).toBeNull();
    expect(lines.scrollHeight).toBeGreaterThan(lines.clientHeight);
    expect(lines.scrollTop + lines.clientHeight).toBeGreaterThanOrEqual(lines.scrollHeight - 1);
  });

  it('says plainly that nothing was stored, or that it could not be read, with nothing to copy', () => {
    const box = show(single({ ...LOG, machine: null, attempt: null, cut: false, text: '' }));
    expect(box.querySelector('.about')!.textContent).toBe(
      "Nothing is stored for this render. It may have been started again meanwhile; else the worker's own log on the machine may say more.");
    expect(box.querySelector('pre, .copy, .download')).toBeNull();
    box.querySelector<HTMLButtonElement>('[mat-dialog-close]')!.click();
    settle();
    api.answers['jobs/77/last-output/'] = refusal(503, null);
    fixture.nativeElement.querySelector('.show-log').click();
    settle();
    const boxes = document.querySelectorAll('mat-dialog-container');
    expect(boxes[boxes.length - 1].querySelector('[role=alert]')!.textContent).toContain('could not be read');
  });

  it('a part that is tried again keeps the log of its failure, one that only waits has none', () => {
    const page = open(RenderPartsComponent, { render: render({ state: 'rendering' }), projectId: 'p1' }, {
      [PIECES]: { count: 4, results: [
        piece(1, { state: 'waiting', attempt_note: 'Failed on A. Retry 1 of 2' }), piece(2, { state: 'waiting' }),
        piece(3, { state: 'rendering', attempt_note: 'Failed on A. Retry 1 of 2' }), piece(4, { attempt_note: 'Failed on A' }),
      ] },
    });
    const buttons = Array.from(page.querySelectorAll('.show-log')).map(button => button.getAttribute('aria-label'));
    expect(buttons).toEqual(['Show log: Frame 1', 'Show log: Frame 3']);
  });

  it('the focus stays in the list when the frame was started again while its log was open', async () => {
    const page = open(RenderPartsComponent, { render: render({ state: 'failed' }), projectId: 'p1' }, {
      [PIECES]: { count: 1, results: [failedPiece(2, { job: 42 })] }, 'jobs/42/last-output/': LOG,
    });
    page.querySelector<HTMLButtonElement>('.show-log')!.focus();
    const box = show(page);
    api.answers[PIECES] = { count: 1, results: [piece(2, { state: 'waiting' })] };
    fixture.componentRef.setInput('render', render({ state: 'rendering' }));
    settle();
    expect(page.querySelector('.show-log')).toBeNull();
    box.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', keyCode: 27, bubbles: true }));
    settle();
    await fixture.whenStable();
    expect(document.querySelector('mat-dialog-container')).toBeNull();
    expect(document.activeElement).toBe(page.querySelector('.only-failed input'));
  });

  it('copies the text, or says that it could not', () => {
    const box = show(single(LOG));
    const copy = spyOn(TestBed.inject(Clipboard), 'copy').and.returnValues(true, false);
    for (const said of ['Copied.', 'Could not copy']) {
      box.querySelector<HTMLButtonElement>('.copy')!.click();
      settle();
      expect(box.querySelector('.said')!.textContent).toContain(said);
    }
    const file = `Still\nBlender's output from Workstation 1, try 2, only its end.\n\n${LOG.text}`;
    expect(copy.calls.allArgs()).toEqual([[file], [file]]);
  });

  it('gives the file a name every system takes', () => {
    expect(logFileName('Final: v2/über, frame 3')).toBe('Final-v2-über-frame-3-log.txt');
    expect(logFileName('...')).toBe('render-log.txt');
  });
});
