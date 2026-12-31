// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatSnackBar } from '@angular/material/snack-bar';
import { AuthService } from '../../core/services/auth.service';
import { ADMIN_USER, AuthStub, PERSON_USER } from '../../core/services/auth.fixtures';
import { RenderPiece } from '../../core/services/project-renders.service';
import { FakeApi, refusal } from './fake-api.fixtures';
import { failedPiece, piece, render } from './project-page.fixtures';
import { RenderPartsComponent } from './render-parts.component';

const PIECES = 'projects/p1/renders/animation/1/pieces/';
const DONE = { state: 'done', done: 240 } as const;

describe('Every frame of a render (#869)', () => {
  let api: FakeApi;
  let fixture: ComponentFixture<RenderPartsComponent>;

  function open(results: RenderPiece[], overrides: Parameters<typeof render>[0] = {}, user = ADMIN_USER, count = results.length): HTMLElement {
    api = new FakeApi({ [PIECES]: { count, results } });
    TestBed.configureTestingModule({ providers: [api.provide(), { provide: AuthService, useValue: new AuthStub(user) }] });
    fixture = TestBed.createComponent(RenderPartsComponent);
    fixture.componentRef.setInput('projectId', 'p1');
    document.body.append(fixture.nativeElement);
    show(overrides);
    return fixture.nativeElement;
  }
  function settle(): void {
    for (let i = 0; i < 3; i++) {
      fixture.detectChanges();
      TestBed.tick();
    }
  }
  function show(overrides: Parameters<typeof render>[0]): void {
    fixture.componentRef.setInput('render', render(overrides));
    settle();
  }
  const answer = (results: RenderPiece[], count = results.length): void => { api.answers[PIECES] = { count, results }; };
  const cells = (page: HTMLElement): string[] => Array.from(page.querySelectorAll('tbody tr'))
    .map(row => Array.from(row.children).map(cell => cell.textContent!.trim()).filter(Boolean).join(' | '));
  function click(selector: string): void {
    fixture.nativeElement.querySelector(selector).click();
    settle();
  }

  it('lists the frames with state, machine and render time', () => {
    const page = open([piece(1), piece(2, { state: 'rendering', image: null, render_time_seconds: null })]);
    expect(cells(page)).toEqual(['Frame 1 | Done | Workstation 1 | 2 min 5 s | Show', 'Frame 2 | Rendering | Workstation 1']);
    expect(api.asked).toEqual([`GET ${PIECES}?limit=25&offset=0`]);
  });

  it('a failed frame says why, as text, and can be tried again by its job', () => {
    const hostile = '<img src=x onerror="window.__xss=1">';
    const page = open([failedPiece(3, { job: 77, reason: hostile })], DONE);
    expect(page.querySelector('app-job-error-message')!.textContent).toContain(hostile);
    expect(page.querySelector('app-job-error-message img')).toBeNull();
    const said = spyOn(TestBed.inject(MatSnackBar), 'open');
    const changed = jasmine.createSpy('changed');
    fixture.componentInstance.changed.subscribe(changed);
    api.since();
    api.answers['jobs/77/requeue/'] = refusal(409, { error: 'It renders already.' });
    click('.again');
    expect(said.calls.mostRecent().args[0]).toBe('It renders already.');
    expect(changed).toHaveBeenCalled();
    show(DONE);
    expect(api.asked).toEqual(['POST jobs/77/requeue/', `GET ${PIECES}?limit=25&offset=0`]);
  });

  it('a canceled frame is tried again as a missing one', () => {
    open([failedPiece(3, { job: 77, state: 'canceled', reason: null })], { state: 'canceled' });
    const said = spyOn(TestBed.inject(MatSnackBar), 'open');
    api.answers['jobs/77/requeue/'] = {};
    click('.again');
    expect(said.calls.mostRecent().args[0]).toBe('Missing parts wait to be rendered again');
  });

  it('a frame whose tiles could not be joined has a reason but no button', () => {
    const page = open([failedPiece(3, { id: 'frame-9', job: null, actions: [], reason: 'The tiles could not be joined.' })]);
    expect(page.querySelector('tbody')!.textContent).toContain('The tiles could not be joined.');
    expect(page.querySelector('tbody .do button')).toBeNull();
  });

  it('a waiting frame tells of its earlier tries', () => {
    const page = open([piece(1, { state: 'waiting', image: null, attempt_note: 'Failed on A and B. Retry 2 of 2' })]);
    expect(cells(page)[0]).toContain('Failed on A and B. Retry 2 of 2');
  });

  it('a person sees no machine column', () => {
    expect(open([piece(1, { machine: null })], {}, PERSON_USER).querySelector('thead')!.textContent).not.toContain('Machine');
  });

  it('#881: names the card beside the machine, and nothing where it is not known', () => {
    const page = open([
      piece(1, { rendered_on: '2 x Radeon RX 7900 XT' }), piece(2, { rendered_on_unknown: 'not_recorded' }),
      piece(3, { machine: null, rendered_on: 'Processor' }),
    ]);
    expect(Array.from(page.querySelectorAll('tbody .machine')).map(cell => cell.textContent))
      .toEqual(['Workstation 1, 2 x Radeon RX 7900 XT', 'Workstation 1', 'removed machine, Processor']);
  });

  it('reads one page at a time, and at a refresh only the page that is shown', () => {
    const page = open([piece(1)], {}, ADMIN_USER, 60);
    click('.next');
    click('.next');
    click('.next');
    expect(page.querySelector('.pages')!.textContent).toContain('51 to 51 of 60');
    expect(api.since().at(-1)).toBe(`GET ${PIECES}?limit=25&offset=50`);
    show({ done: 155 });
    expect(api.since()).toEqual([`GET ${PIECES}?limit=25&offset=50`]);
  });

  it('goes back to the last page when the list became shorter', () => {
    const page = open([piece(1)], {}, ADMIN_USER, 60);
    click('.next');
    click('.next');
    api.since();
    answer([piece(1)], 30);
    show({ done: 155 });
    expect(api.since()).toEqual([`GET ${PIECES}?limit=25&offset=50`, `GET ${PIECES}?limit=25&offset=25`]);
    expect(page.querySelector('.pages')!.textContent).toContain('26 to 26 of 30');
  });

  it('asks for the failed ones only when that is ticked, from the first page', () => {
    const page = open([piece(1)], DONE, ADMIN_USER, 60);
    click('.next');
    answer([]);
    api.since();
    click('.only-failed input');
    expect(api.since()).toEqual([`GET ${PIECES}?limit=25&offset=0&state=failed`]);
    expect(page.textContent).toContain('Nothing failed.');
  });

  it('a render that failed without a failed part says so', () => {
    const failed = { state: 'failed', failed: 1, reason: 'A frame was deleted.' } as const;
    const page = open([], failed);
    click('.only-failed input');
    expect(page.textContent).toContain('No single part failed; the reason is above.');
  });

  it('after "Try again" the focus goes to the next failed frame, after the last one to "Only failed"', () => {
    const page = open([failedPiece(1), piece(2), failedPiece(3), failedPiece(4)]);
    page.querySelectorAll<HTMLButtonElement>('.again')[1].focus();
    answer([failedPiece(1), piece(2), piece(3), failedPiece(4)]);
    show({ failed: 2 });
    expect(document.activeElement?.getAttribute('aria-label')).toBe('Try again: Frame 4');
    answer([piece(1), piece(2), piece(3), piece(4)]);
    show({ failed: 0 });
    expect(document.activeElement).toBe(page.querySelector('.only-failed input'));
  });

  it('is read at each refresh while the render goes on, then no more; an answer that failed is asked for again', () => {
    const page = open([piece(1)]);
    show({});
    expect(api.since().length).toBe(2);
    api.answers[PIECES] = refusal(503, null);
    show(DONE);
    expect(page.textContent).toContain('It is asked for again.');
    expect(cells(page).length).toBe(1);
    answer([piece(1), piece(2)]);
    show(DONE);
    show(DONE);
    expect(api.since().length).toBe(2);
    expect(cells(page).length).toBe(2);
  });
});
