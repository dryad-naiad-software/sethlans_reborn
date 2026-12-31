// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Location } from '@angular/common';
import { TestBed, fakeAsync, tick } from '@angular/core/testing';
import { NavigationEnd, Router, provideRouter } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { Observable, Subject, filter, firstValueFrom, of, throwError } from 'rxjs';
import { ProjectService } from '../../core/services/project.service';
import { HistoryEntry, HistoryPage, HistoryQuery, RenderHistoryService } from '../../core/services/render-history.service';
import { WorkerService } from '../../core/services/worker.service';
import { TYPING_MS } from '../../shared/search-field.component';
import { HistoryPageComponent } from './history-page.component';
import { FROM_THE_START } from './history-query.util';
import { renderText, resultText, tookText } from './history-text.util';

const SINCE = '2026-06-08T12:00:00Z';

function entry(id: number, patch: Partial<HistoryEntry> = {}): HistoryEntry {
  return {
    id, project: 'p1', project_name: 'Harbour', render_kind: 'animation', render: '3', render_name: 'Walk', job: id,
    piece: `Frame ${id}`, thumbnail: null, result: 'done', tried_again: null, renderer: 'BLENDER',
    started_at: '2026-06-15T09:00:00Z', ended_at: '2026-06-15T09:02:00Z', render_time_seconds: 65, machine: 'Workstation 1',
    rendered_on: 'Radeon RX 7900 XT', rendered_on_unknown: null, ...patch,
  };
}
const page = (results: HistoryEntry[], next: string | null = null): HistoryPage => ({ since: SINCE, kept_days: 90, next, results });

describe('The words of a try (#885)', () => {
  const results: [Partial<HistoryEntry>, string][] = [
    [{}, 'Done'], [{ result: 'failed', tried_again: false }, 'Failed'], [{ result: 'failed', tried_again: true }, 'Failed, tried again'],
    [{ result: 'handed_back' }, 'Handed back'], [{ result: 'canceled' }, 'Canceled'],
  ];
  for (const [patch, text] of results) it(`#885: says ${text}`, () => expect(resultText(entry(1, patch))).toBe(text));

  it('#885: a single image has only its name', () => {
    expect([renderText(entry(12)), renderText(entry(1, { piece: null }))]).toEqual(['Walk, Frame 12', 'Walk']);
  });

  it('#885: takes the time the machine reported, else the time from start to end', () => {
    expect([65, null, 0, 4800].map(render_time_seconds => tookText(entry(1, { render_time_seconds }))))
      .toEqual(['1 min 5 s', '2 min 0 s', '1 s', '1 h 20 min']);
  });
});

describe('HistoryPageComponent (#885)', () => {
  let list: jasmine.Spy<(query: HistoryQuery) => Observable<HistoryPage>>;
  let harness: RouterTestingHarness;
  /** What the page would ask for now to see whether there is something newer, and the answers to it. */
  let newer: () => HistoryQuery | null;
  let looked: Subject<HistoryPage>;
  let el: HTMLElement;

  beforeEach(() => {
    looked = new Subject();
    list = jasmine.createSpy('list').and.returnValue(of(page([entry(2), entry(1)])));
    TestBed.configureTestingModule({
      providers: [
        provideRouter([{ path: 'history', component: HistoryPageComponent }]),
        { provide: RenderHistoryService, useValue: { list, look: (query: typeof newer) => { newer = query; return looked; } } },
        { provide: ProjectService, useValue: { list: () => of([{ id: 'p2', name: 'Kitchen' }, { id: 'p1', name: 'Harbour' }]) } },
        { provide: WorkerService, useValue: { list: () => of([
          { uuid: 'm1', name: 'Workstation 1', approval: 'accepted' }, { uuid: 'm2', name: 'Newcomer', approval: 'pending' }]) } },
      ],
    });
  });

  async function open(query = ''): Promise<void> {
    harness = await RouterTestingHarness.create(`/history${query}`);
    el = harness.routeNativeElement!;
  }
  async function settle(): Promise<void> {
    await harness.fixture.whenStable();
    harness.detectChanges();
  }
  const last = (): HistoryQuery => list.calls.mostRecent().args[0];
  const text = (selector: string): string => (el.querySelector(selector)?.textContent ?? '').replace(/\s+/g, ' ').trim();
  const whats = (): string[] => Array.from(el.querySelectorAll('.what .more')).map(what => what.textContent!);
  const button = (selector: string): HTMLButtonElement | null => el.querySelector(selector);
  const options = (name: string): string[] => Array.from(el.querySelectorAll(`[data-name=${name}] option`)).map(o => o.textContent!);
  function choose(name: string, value: string): Promise<void> {
    const select = el.querySelector<HTMLSelectElement>(`[data-name=${name}]`)!;
    select.value = value;
    select.dispatchEvent(new Event('change'));
    return settle();
  }

  it('#885: shows the last 7 days, who rendered what, and how long it is kept', async () => {
    await open();
    expect(Date.now() - Date.parse(last().since!)).toBeCloseTo(7 * 86_400_000, -5);
    expect(whats()).toEqual(['Walk, Frame 2', 'Walk, Frame 1']);
    expect([text('.machine span'), text('.machine .more')]).toEqual(['Workstation 1', 'Radeon RX 7900 XT']);
    expect(text('.sentence')).toBe('Kept for 90 days.');
    expect(el.querySelector('a.project')!.getAttribute('href')).toBe('/projects/p1?render=animation-3');
    expect(options('project')).toEqual(['All projects', 'Harbour', 'Kitchen']);
    expect(options('machine')).toEqual(['All machines', 'Workstation 1']);
  });

  it('#885: a deleted project keeps its name without a link, and a name is only text', async () => {
    const hostile = '<img src=x onerror="window.__xss=1">';
    list.and.returnValue(of(page([entry(1, { project: null, render: null, project_name: hostile, machine: hostile })])));
    await open();
    expect(el.querySelector('.what a')).toBeNull();
    expect([text('.project'), el.querySelector('table img')]).toEqual([hostile, null]);
  });

  it('#885: what is chosen stands in the address, and Back takes it back', async () => {
    await open('?machine=gone&result=nonsense');
    expect(last()).toEqual(jasmine.objectContaining({ machine: 'gone', result: '' }));
    expect(options('machine')).toEqual(['All machines', 'The chosen machine', 'Workstation 1']);
    await choose('machine', '');
    await choose('result', 'failed');
    await choose('period', 'all');
    const location = TestBed.inject(Location);
    expect(location.path()).toBe('/history?result=failed&period=all');
    expect(last()).toEqual(jasmine.objectContaining({ result: 'failed', since: FROM_THE_START }));
    TestBed.inject(Router).setUpLocationChangeListener();
    const back = firstValueFrom(TestBed.inject(Router).events.pipe(filter(event => event instanceof NavigationEnd)));
    location.back();
    await back;
    await settle();
    expect(last().since).not.toBe(FROM_THE_START);
    expect(el.querySelector<HTMLSelectElement>('[data-name=period]')!.value).toBe('7');
  });

  it('#885: "Show more" goes on from the last line in the same period, with the focus on the first new one', async () => {
    list.and.returnValue(of(page([entry(2)], 'place')));
    await open();
    document.body.append(el);
    list.and.returnValue(of(page([entry(1)])));
    button('.show-more')!.focus();
    button('.show-more')!.click();
    await settle();
    expect(last()).toEqual(jasmine.objectContaining({ cursor: 'place', since: SINCE }));
    expect(whats()).toEqual(['Walk, Frame 2', 'Walk, Frame 1']);
    expect(button('.show-more')).toBeNull();
    expect(document.activeElement).toBe(el.querySelectorAll('.what')[1]);
  });

  it('#885: an error keeps the list, says when it is an earlier one, and can be tried again', async () => {
    await open();
    list.and.returnValue(throwError(() => ({ status: 503 })));
    await choose('result', 'failed');
    expect(text('.problem')).toBe('The history could not be read. The list below is from before. Try again');
    expect(whats().length).toBe(2);
    list.and.returnValue(of(page([entry(9)])));
    button('.again')!.click();
    await settle();
    expect([text('.problem'), whats()]).toEqual(['', ['Walk, Frame 9']] as never);
  });

  it('#885: says that a chosen project is gone', async () => {
    list.and.returnValue(throwError(() => ({ status: 400, error: { project: ['x'] } })));
    await open('?project=p9');
    expect(text('.problem')).toContain('This project does not exist any more.');
    expect(el.querySelector('mat-spinner')).toBeNull();
  });

  it('#885: an answer to an earlier choice that comes late is not shown', async () => {
    const late = new Subject<HistoryPage>();
    list.and.returnValue(late);
    await open();
    list.and.returnValue(of(page([entry(9)])));
    await choose('result', 'failed');
    late.next(page([entry(1)]));
    await settle();
    expect(whats()).toEqual(['Walk, Frame 9']);
  });

  it('#885: tells an empty history from a choice that nothing matches', async () => {
    list.and.returnValue(of(page([])));
    await open();
    expect(last()).toEqual({ since: FROM_THE_START, limit: 1 });
    expect(text('.empty-state')).toBe('Nothing is recorded yet. The history starts with the first render after this version was installed.');
    list.and.callFake(query => of(page(query.limit === 1 || query.since === FROM_THE_START ? [entry(1)] : [])));
    await choose('result', 'canceled');
    expect(text('.empty-state p')).toBe('No render matches.');
    button('.show-all')!.click();
    await settle();
    expect(whats()).toEqual(['Walk, Frame 1']);
    expect(TestBed.inject(Location).path()).toBe('/history?period=all');
  });

  it('#885: the list stands still when something ended; a button shows it', async () => {
    await open();
    const since = entry(2).ended_at;
    expect(newer()).toEqual(jasmine.objectContaining({ since, limit: 1 }));
    looked.next(page([entry(2)])); // still the newest one that is shown
    harness.detectChanges();
    expect(button('.show-new')).toBeNull();
    looked.next(page([entry(3)]));
    harness.detectChanges();
    expect(whats().length).toBe(2);
    expect(newer()).toBeNull(); // it is known already
    list.and.returnValue(of(page([entry(3), entry(2)])));
    button('.show-new')!.click();
    harness.detectChanges();
    expect(whats()[0]).toBe('Walk, Frame 3');
    expect(button('.show-new')).toBeNull();
  });

  it('#885: what was found for an earlier choice says nothing about the list that is shown now', async () => {
    await open();
    newer();
    list.and.returnValue(of(page([entry(2)])));
    await choose('result', 'failed');
    looked.next(page([entry(3)]));
    harness.detectChanges();
    expect(button('.show-new')).toBeNull();
  });

  it('#885: searches when the typing pauses, as one entry of the browser', fakeAsync(() => {
    void open();
    tick();
    harness.detectChanges();
    const field = el.querySelector<HTMLInputElement>('.search')!;
    for (const typed of ['wal', 'walk ']) {
      field.value = typed;
      field.dispatchEvent(new Event('input'));
      tick(TYPING_MS / 2);
    }
    tick(TYPING_MS);
    expect(last().search).toBe('walk');
    expect(TestBed.inject(Location).path()).toBe('/history?search=walk');
  }));
});
