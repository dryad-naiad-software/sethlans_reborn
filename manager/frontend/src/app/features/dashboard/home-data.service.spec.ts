// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { projectRow } from '../../shared/project-card/project-card.fixtures';
import { HomeDataService, HomeProjects } from './home-data.service';
import { homeSentence } from './home-sentence.util';
import { Farm } from './machine-lines.util';

describe('HomeDataService (#863)', () => {
  let service: HomeDataService;
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({ providers: [provideHttpClient(), provideHttpClientTesting()] });
    service = TestBed.inject(HomeDataService);
    http = TestBed.inject(HttpTestingController);
  });
  afterEach(() => http.verify());

  it('#863: asks for open, finished and failed projects and answers them as one', () => {
    const seen: HomeProjects[] = [];
    const sub = service.pollProjects().subscribe(home => seen.push(home));
    const order = 'ordering=-last_activity';
    http.expectOne(`/api/projects/?state=rendering&state=assembling&state=waiting&${order}`)
      .flush([projectRow('A'), projectRow('B', { state: 'waiting' }), projectRow('C', { state: 'assembling' })]);
    http.expectOne(`/api/projects/?state=done&${order}&limit=4`).flush([projectRow('D', { state: 'done' })]);
    expect(seen).toEqual([]);
    http.expectOne(`/api/projects/?state=failed&${order}&limit=6`).flush([]);
    expect(seen.map(home => [home.active.map(p => p.name), home.waiting, home.done.length])).toEqual([[['A', 'C'], 1, 1]]);
    sub.unsubscribe();
  });

  for (const status of ['RENDERING', 'IDLE']) {
    it(`#863: asks for the running renders ${status === 'IDLE' ? 'not at all while no machine renders' : 'once'}`, () => {
      let farm!: Farm;
      const sub = service.pollFarm().subscribe(found => { farm = found; });
      http.expectOne('/api/heartbeat/').flush([{ id: 1, uuid: 'u', name: 'M', status, card_status: null, gpu_name: '' }]);
      if (status === 'RENDERING') {
        // A failure here leaves only the project's name out.
        http.expectOne('/api/jobs/?status=RENDERING').flush(null, { status: 500, statusText: 'no' });
      }
      expect([farm.workers.length, farm.running.length]).toEqual([1, 0]);
      sub.unsubscribe();
    });
  }
});

describe('The sentence on Home (#863)', () => {
  const home = (rendering: number, joining: number, waiting: number): HomeProjects => ({
    active: [...Array(rendering).fill(projectRow('R')), ...Array(joining).fill(projectRow('J', { state: 'assembling' }))],
    waiting, done: [], failed: [],
  });
  const cases: [HomeProjects, boolean, number | null, string][] = [
    [home(2, 0, 1), true, 2, '2 projects are rendering on 2 machines. 1 more is waiting.'],
    [home(1, 0, 0), true, 1, '1 project is rendering on 1 machine.'],
    [home(1, 0, 3), true, 0, '1 project is rendering. 3 more are waiting.'],
    [home(2, 0, 0), false, null, '2 of your projects are rendering.'],
    [home(0, 1, 0), true, 0, '1 project is being put together.'],
    [home(0, 0, 2), false, null, 'Nothing is rendering. 2 projects are waiting.'],
    [home(0, 0, 0), true, 0, 'Nothing is rendering.'],
  ];
  for (const [projects, isAdmin, machines, sentence] of cases) {
    it(`#863: "${sentence}"`, () => expect(homeSentence(projects, isAdmin, machines)).toBe(sentence));
  }
});
