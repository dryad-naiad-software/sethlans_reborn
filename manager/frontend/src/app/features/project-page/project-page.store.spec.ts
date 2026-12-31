// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { HttpErrorResponse } from '@angular/common/http';
import { TestBed } from '@angular/core/testing';
import { of, throwError } from 'rxjs';
import { ProjectRender, ProjectRendersService } from '../../core/services/project-renders.service';
import { ProjectService } from '../../core/services/project.service';
import { projectRow } from '../../shared/project-card/project-card.fixtures';
import { ProjectPageStore } from './project-page.store';
import { render } from './project-page.fixtures';

const many = (count: number): ProjectRender[] =>
  Array.from({ length: count }, (_, index) => render({ kind: 'single', id: String(100 + index), name: `R${index}`, state: 'done' }));

describe('Which renders the project page shows (#869)', () => {
  let answer: ProjectRender[];
  let list: jasmine.Spy;
  let get: jasmine.Spy;
  let store: ProjectPageStore;

  function start(renders: ProjectRender[], wanted: string | null = null): void {
    answer = renders;
    list = jasmine.createSpy('list').and.callFake((_id: string, limit: number) =>
      of({ count: answer.length, results: answer.slice(0, limit) }));
    get = jasmine.createSpy('get').and.returnValue(of(projectRow('P', null)));
    TestBed.configureTestingModule({
      providers: [
        ProjectPageStore, { provide: ProjectRendersService, useValue: { list } }, { provide: ProjectService, useValue: { get } },
      ],
    });
    store = TestBed.inject(ProjectPageStore);
    store.wanted.set(wanted);
    store.projectId.set('p1');
    TestBed.tick();
  }
  const again = (renders: ProjectRender[]): void => { answer = renders; store.refresh(); TestBed.tick(); };
  const others = (): string[] => store.others().map(({ name }) => name);

  it('the current render is on top, the others follow newest first', () => {
    start([render(), ...many(2)]);
    expect(store.top()?.name).toBe('Final');
    expect(others()).toEqual(['R0', 'R1']);
    expect(list.calls.count() + get.calls.count()).toBe(2);
  });

  it('a refresh with another current render does not change what is on top; a new render starts over', () => {
    start([render(), ...many(1)]);
    const news = render({ id: '9', name: 'New' });
    again([news, render({ state: 'done' }), ...many(1)]);
    expect(store.top()?.name).toBe('Final');
    expect(others()).toEqual(['New', 'R0']);
    store.startOver();
    TestBed.tick();
    expect(store.top()?.name).toBe('New');
  });

  it('when the one on top was deleted, the current one follows', () => {
    start([render(), ...many(2)]);
    again(many(2));
    expect(store.top()?.name).toBe('R0');
    expect(store.gone()).toBeFalse();
  });

  it('the address chooses the render on top, and without it the first one is back', () => {
    start([render(), ...many(2)], 'single-101');
    expect(store.top()?.name).toBe('R1');
    expect(others()).toEqual(['Final', 'R0']);
    store.wanted.set(null);
    expect(store.top()?.name).toBe('Final');
  });

  it('an old render of the address is looked for among all, and nothing else is shown until then', () => {
    start([render(), ...many(60)], 'single-140');
    expect(list.calls.allArgs()).toEqual([['p1', 26], ['p1', 1000], ['p1', 66]]);
    expect(store.top()?.name).toBe('R40');
    expect(others().length).toBe(25);
  });

  it('a render of the address that does not exist is said to be gone, with the current one instead', () => {
    start([render()], 'animation-77');
    expect(store.gone()).toBeTrue();
    expect(store.top()?.name).toBe('Final');
  });

  it('looks once among all for a render that is gone, however often the page is read again', () => {
    start([render(), ...many(40)], 'animation-77');
    const limits = (): number[] => list.calls.allArgs().map(([, limit]) => limit);
    expect(limits()).toEqual([26, 1000, 26]);
    expect([store.loaded(), store.gone(), store.top()?.name]).toEqual([true, true, 'Final']);
    again(answer);
    expect(limits()).toEqual([26, 1000, 26, 26]);
  });

  it('an older chosen render that is deleted is looked for once more, then said to be gone', () => {
    start([render(), ...many(80)], 'single-140');
    list.calls.reset();
    again(answer.filter(one => one.id !== '140'));
    expect(list.calls.allArgs().map(([, limit]) => limit)).toEqual([66, 1000, 26]);
    expect(store.gone()).toBeTrue();
  });

  it('comes to rest when the chosen render is far down for the server but first on the page', () => {
    start([render(), ...many(60)], 'animation-1');
    list.calls.reset();
    again([...many(60), render({ state: 'done' })]);
    expect(list.calls.allArgs().map(([, limit]) => limit)).toEqual([26, 1000, 85]);
    again(answer);
    expect(list.calls.count()).toBe(4);
    expect(store.top()?.name).toBe('Final');
  });

  it('shows 25 others, then 25 more with one request', () => {
    start([render(), ...many(30)]);
    expect([others().length, store.hasMore()]).toEqual([25, true]);
    list.calls.reset();
    store.showMore();
    TestBed.tick();
    expect(list.calls.allArgs()).toEqual([['p1', 51]]);
    expect([others().length, store.hasMore()]).toEqual([30, false]);
  });

  it('no renders: loaded, with nothing on top', () => {
    start([]);
    expect([store.loaded(), store.top(), store.open()]).toEqual([true, null, false]);
  });

  it('a project that is missing is said to be missing; another failure is said and asked again', () => {
    start([render()]);
    get.and.returnValue(throwError(() => new HttpErrorResponse({ status: 503 })));
    again(answer);
    expect([store.failed(), store.missing(), store.top()?.name]).toEqual([true, false, 'Final']);
    get.and.returnValue(of(projectRow('P', null)));
    again(answer);
    expect(store.failed()).toBeFalse();
    get.and.returnValue(throwError(() => new HttpErrorResponse({ status: 404 })));
    again(answer);
    expect(store.missing()).toBeTrue();
  });
});
