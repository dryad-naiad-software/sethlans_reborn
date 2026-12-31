// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Location } from '@angular/common';
import { TestBed, fakeAsync, tick } from '@angular/core/testing';
import { NavigationEnd, Router } from '@angular/router';
import { Subject, filter, firstValueFrom, of, throwError } from 'rxjs';
import { HistoryPage } from '../../core/services/render-history.service';
import { TYPING_MS } from '../../shared/search-field.component';
import { HistoryHarness, answer, entry } from './history-page.harness.spec';
import { FROM_THE_START } from './history-query.util';

describe('What the History page shows (#885)', () => {
  let page: HistoryHarness;

  beforeEach(() => { page = new HistoryHarness(); });

  it('#885: shows the last 7 days, who rendered what, and how long it is kept', async () => {
    await page.open();
    expect(Date.now() - Date.parse(page.last().since!)).toBeCloseTo(7 * 86_400_000, -5);
    expect(page.whats()).toEqual(['Walk, Frame 2', 'Walk, Frame 1']);
    expect([page.text('.machine span'), page.text('.machine .more')]).toEqual(['Workstation 1', 'Radeon RX 7900 XT']);
    expect(page.text('.sentence')).toBe('Kept for 90 days.');
    expect(page.el.querySelector('a.project')!.getAttribute('href')).toBe('/projects/p1?render=animation-3');
    expect(page.options('project')).toEqual(['All projects', 'Harbour', 'Kitchen']);
    expect(page.options('machine')).toEqual(['All machines', 'Workstation 1']);
  });

  it('#885: a deleted project keeps its name without a link, and a name is only text', async () => {
    const hostile = '<img src=x onerror="window.__xss=1">';
    page.list.and.returnValue(of(answer([entry(1, { project: null, render: null, project_name: hostile, machine: hostile })])));
    await page.open();
    expect(page.el.querySelector('.what a')).toBeNull();
    expect([page.text('.project'), page.el.querySelector('table img')]).toEqual([hostile, null]);
  });

  it('#885: what is chosen stands in the address, and Back takes it back', async () => {
    await page.open('?machine=gone&result=nonsense');
    expect(page.last()).toEqual(jasmine.objectContaining({ machine: 'gone', result: '' }));
    expect(page.options('machine')).toEqual(['All machines', 'The chosen machine', 'Workstation 1']);
    await page.choose('machine', '');
    await page.choose('result', 'failed');
    await page.choose('period', 'all');
    const location = TestBed.inject(Location);
    expect(location.path()).toBe('/history?result=failed&period=all');
    expect(page.last()).toEqual(jasmine.objectContaining({ result: 'failed', since: FROM_THE_START }));
    TestBed.inject(Router).setUpLocationChangeListener();
    const back = firstValueFrom(TestBed.inject(Router).events.pipe(filter(event => event instanceof NavigationEnd)));
    location.back();
    await back;
    await page.settle();
    expect(page.last().since).not.toBe(FROM_THE_START);
    expect(page.el.querySelector<HTMLSelectElement>('[data-name=period]')!.value).toBe('7');
  });

  it('#885: says that a chosen project is gone', async () => {
    page.list.and.returnValue(throwError(() => ({ status: 400, error: { project: ['x'] } })));
    await page.open('?project=p9');
    expect(page.text('.problem')).toContain('This project does not exist any more.');
    expect([page.el.querySelector('mat-spinner'), page.button('.again')]).toEqual([null, null]);
    page.list.and.returnValue(of(answer([entry(1)])));
    page.button('.drop-choice')!.click();
    await page.settle();
    expect([page.last().project, page.text('.problem'), page.whats().length]).toEqual(['', '', 1]);
  });

  it('#885: an answer to an earlier choice that comes late is not shown', async () => {
    const late = new Subject<HistoryPage>();
    page.list.and.returnValue(late);
    await page.open();
    page.list.and.returnValue(of(answer([entry(9)])));
    await page.choose('result', 'failed');
    late.next(answer([entry(1)]));
    await page.settle();
    expect(page.whats()).toEqual(['Walk, Frame 9']);
  });

  it('#885: tells an empty history from a choice that nothing matches', async () => {
    page.list.and.returnValue(of(answer([])));
    await page.open();
    expect(page.last()).toEqual({ since: FROM_THE_START, limit: 1 });
    expect(page.text('.empty-state')).toBe('Nothing is recorded yet. The history starts with the first render after this version was installed.');
    page.list.and.callFake(query => of(answer(query.limit === 1 || query.since === FROM_THE_START ? [entry(1)] : [])));
    await page.choose('result', 'canceled');
    expect(page.text('.empty-state p')).toBe('No render matches.');
    await page.choose('result', '');
    expect(page.text('.empty-state p')).toBe('Nothing ended in this period.');
    page.button('.show-all')!.click();
    await page.settle();
    expect(page.whats()).toEqual(['Walk, Frame 1']);
    expect(TestBed.inject(Location).path()).toBe('/history?period=all');
  });

  it('#885: searches when the typing pauses, as one entry of the browser', fakeAsync(() => {
    void page.open();
    tick();
    page.router.detectChanges();
    const field = page.el.querySelector<HTMLInputElement>('.search')!;
    for (const typed of ['wal', 'walk ']) {
      field.value = typed;
      field.dispatchEvent(new Event('input'));
      tick(TYPING_MS / 2);
    }
    tick(TYPING_MS);
    expect(page.last().search).toBe('walk');
    expect(TestBed.inject(Location).path()).toBe('/history?search=walk');
  }));
});
