// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Location } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import { signal } from '@angular/core';
import { TestBed, fakeAsync, tick } from '@angular/core/testing';
import { MatDialog } from '@angular/material/dialog';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { Router, provideRouter } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { EMPTY, NEVER, Observable, Subject, of, throwError } from 'rxjs';
import { environment } from '../../../environments/environment';
import { AuthStub, PERSON_USER } from '../../core/services/auth.fixtures';
import { AuthService } from '../../core/services/auth.service';
import { PollErrorHandler, poll } from '../../core/services/polling.util';
import { ProjectDetail, ProjectQuery, ProjectService } from '../../core/services/project.service';
import { ViewportService } from '../../core/services/viewport.service';
import { projectRow } from '../../shared/project-card/project-card.fixtures';
import { TYPING_MS } from '../../shared/search-field.component';
import { ProjectListComponent } from './project-list.component';

const PLAIN: ProjectQuery = { states: [], search: '', ordering: '-last_activity', limit: 25 };

describe('ProjectListComponent (#863)', () => {
  const phone = signal(false);
  let dialog: jasmine.Spy;
  let pollList: jasmine.Spy<(query?: ProjectQuery, onError?: PollErrorHandler) => Observable<ProjectDetail[]>>;
  let harness: RouterTestingHarness;

  beforeEach(() => {
    phone.set(false);
    dialog = jasmine.createSpy('open').and.returnValue({ afterClosed: () => EMPTY });
    pollList = jasmine.createSpy('pollList').and.returnValue(of([projectRow('Kitchen'), projectRow('Harbour')]));
    TestBed.configureTestingModule({
      imports: [NoopAnimationsModule],
      providers: [
        provideRouter([{ path: 'projects', component: ProjectListComponent }]),
        { provide: AuthService, useValue: new AuthStub(PERSON_USER) },
        { provide: ProjectService, useValue: { pollList } },
        { provide: ViewportService, useValue: { phone, wide: signal(true) } },
        { provide: MatDialog, useValue: { open: dialog } },
      ],
    });
  });

  async function open(url = '/projects'): Promise<HTMLElement> {
    harness = await RouterTestingHarness.create(url);
    return harness.routeNativeElement!;
  }

  /** The navigation has ended and the page shows it. */
  async function settle(): Promise<void> {
    await harness.fixture.whenStable();
    harness.detectChanges();
  }

  const query = (): ProjectQuery => pollList.calls.mostRecent().args[0]!;
  const names = (page: HTMLElement): string[] => Array.from(page.querySelectorAll('.name')).map(name => name.textContent!);
  const button = (page: HTMLElement, text: string): HTMLButtonElement | undefined =>
    Array.from(page.querySelectorAll('button')).find(found => found.textContent!.trim() === text);

  it('#863: asks for the newest activity first and shows a card for each project', async () => {
    const page = await open();
    expect(query()).toEqual(PLAIN);
    expect(names(page)).toEqual(['Kitchen', 'Harbour']);
    expect(button(page, 'Show more projects')).toBeUndefined();
  });

  it('#863: takes search, state and length from the address', async () => {
    const page = await open('/projects?search=kit&state=rendering&show=48');
    expect(query()).toEqual({ states: ['rendering', 'assembling'], search: 'kit', ordering: '-last_activity', limit: 49 });
    expect(page.querySelector<HTMLInputElement>('.search')!.value).toBe('kit');
    expect(page.querySelector<HTMLSelectElement>('select')!.value).toBe('rendering');
  });

  it('#863: an address nobody could have chosen asks for the plain list', async () => {
    await open('/projects?state=nonsense&show=-5');
    expect(query()).toEqual(PLAIN);
  });

  it('#863: a chosen state goes to the address, and Back takes it out again', async () => {
    const page = await open();
    const select = page.querySelector<HTMLSelectElement>('select')!;
    select.value = 'failed';
    select.dispatchEvent(new Event('change'));
    await settle();
    expect(TestBed.inject(Location).path()).toBe('/projects?state=failed');
    expect(query().states).toEqual(['failed']);

    await TestBed.inject(Router).navigateByUrl('/projects');
    await settle();
    expect(select.value).toBe('');
    expect(query()).toEqual(PLAIN);
  });

  it('#863: asks once when the typing pauses, and drops the longer list', fakeAsync(() => {
    let page!: HTMLElement;
    open('/projects?show=48').then(found => { page = found; });
    tick();
    const input = page.querySelector<HTMLInputElement>('.search')!;
    const before = pollList.calls.count();
    for (const text of ['k', 'ki', 'kit ']) {
      input.value = text;
      input.dispatchEvent(new Event('input'));
      tick(TYPING_MS / 2);
    }
    tick(TYPING_MS);
    harness.detectChanges();
    expect(pollList.calls.count()).toBe(before + 1);
    expect(query()).toEqual({ ...PLAIN, search: 'kit' });
    expect(TestBed.inject(Location).path()).toBe('/projects?search=kit');
    expect(input.value).toBe('kit ');
  }));

  it('#863: shows more with a larger limit while there are more', async () => {
    const rows = Array.from({ length: 30 }, (_, i) => projectRow(`P${i}`));
    pollList.and.callFake(asked => of(rows.slice(0, asked!.limit)));
    const page = await open();
    expect(names(page).length).toBe(24);
    const more = button(page, 'Show more projects')!;
    more.focus();
    more.click();
    await settle();
    expect(names(page).length).toBe(30);
    expect(button(page, 'Show more projects')).toBeUndefined();
    expect(document.activeElement).toBe(page.querySelectorAll('.name')[24]);
  });

  it('#863: a refresh keeps the cards, their places and the focus when the order of activity changes', async () => {
    const answers = new Subject<ProjectDetail[]>();
    pollList.and.returnValue(answers);
    const page = await open();
    answers.next([projectRow('Kitchen'), projectRow('Harbour')]);
    harness.detectChanges();
    const focused = page.querySelectorAll<HTMLElement>('.name')[1];
    focused.focus();
    answers.next([projectRow('Newest'), projectRow('Harbour', { done: 200 }), projectRow('Kitchen')]);
    harness.detectChanges();
    expect(names(page)).toEqual(['Newest', 'Kitchen', 'Harbour']);
    expect(document.activeElement).toBe(focused);
  });

  for (const onPhone of [false, true]) {
    it(`#863: without projects there is one sentence and one button (${onPhone ? 'phone' : 'wide'})`, async () => {
      phone.set(onPhone);
      pollList.and.returnValue(of([]));
      const page = await open();
      expect(page.querySelector('.empty-state p')!.textContent).toContain('No projects yet.');
      // #871: the button is a link to the page; a phone has none, its menu has the entry.
      expect(page.querySelectorAll('button').length).toBe(0);
      expect(page.querySelector('a.first-project')?.getAttribute('href') ?? null).toBe(onPhone ? null : '/projects/new');
    });
  }

  it('#863: a search without a match offers the way back', async () => {
    pollList.and.callFake(asked => of(asked!.search ? [] : [projectRow('Kitchen')]));
    const page = await open('/projects?search=zzz');
    expect(page.querySelector('.empty-state')!.textContent).toContain('No project matches.');
    button(page, 'Show all projects')!.focus();
    button(page, 'Show all projects')!.click();
    await settle();
    expect(names(page)).toEqual(['Kitchen']);
    expect(document.activeElement).toBe(page.querySelector('h1'));
  });

  for (const url of ['/projects?search=zzz', '/projects?state=failed']) {
    it(`#863: leaving ${url} without a match keeps the filter and its focus until the answer`, async () => {
      const answers = new Subject<ProjectDetail[]>();
      pollList.and.returnValue(answers);
      const page = await open(url);
      answers.next([]);
      harness.detectChanges();
      const input = page.querySelector<HTMLInputElement>('.search')!;
      input.focus();
      await TestBed.inject(Router).navigateByUrl('/projects');
      await settle();
      expect(query()).toEqual(PLAIN);
      expect(page.querySelector('.search')).toBe(input);
      expect(document.activeElement).toBe(input);
      expect(page.textContent).not.toContain('No projects yet');
      answers.next([projectRow('Kitchen')]);
      harness.detectChanges();
      expect(names(page)).toEqual(['Kitchen']);
      expect(page.querySelector('.search')).toBe(input);
      expect(document.activeElement).toBe(input);
    });
  }

  it('#863: when the card with the focus leaves the chosen state, the focus goes to the heading', async () => {
    const answers = new Subject<ProjectDetail[]>();
    pollList.and.returnValue(answers);
    const page = await open('/projects?state=rendering');
    answers.next([projectRow('Kitchen'), projectRow('Harbour')]);
    harness.detectChanges();
    page.querySelectorAll<HTMLElement>('app-project-card-menu button')[1].focus();
    answers.next([projectRow('Kitchen')]);
    await settle();
    expect(names(page)).toEqual(['Kitchen']);
    expect(document.activeElement).toBe(page.querySelector('h1'));
  });

  it('#863: a failed refresh keeps the cards; a choice that fails does not show those of the one before', async () => {
    let fail!: PollErrorHandler;
    const answers = new Subject<ProjectDetail[]>();
    pollList.and.callFake((_, onError) => { fail = onError!; return answers; });
    const page = await open();
    answers.next([projectRow('Kitchen')]);
    fail(new Error('down'));
    harness.detectChanges();
    expect(page.textContent).toContain('Could not load the projects.');
    expect(names(page)).toEqual(['Kitchen']);

    await TestBed.inject(Router).navigateByUrl('/projects?state=failed');
    await settle();
    fail(new Error('down'));
    harness.detectChanges();
    expect(page.textContent).toContain('Could not load the projects.');
    expect(names(page)).toEqual([]);
    expect(page.querySelector('.empty-state')).toBeNull();
    expect(page.querySelector('select')).not.toBeNull();
    answers.next([projectRow('Harbour')]);
    harness.detectChanges();
    expect(page.textContent).not.toContain('Could not load the projects.');
    expect(names(page)).toEqual(['Harbour']);
  });

  for (const status of [401, 403]) {
    it(`#863: a ${status} ends the polling and says so`, fakeAsync(() => {
      const fetch = jasmine.createSpy().and.returnValue(throwError(() => new HttpErrorResponse({ status })));
      pollList.and.callFake((_, onError) => poll<ProjectDetail[]>(fetch, onError));
      let page!: HTMLElement;
      open().then(found => { page = found; });
      tick(environment.pollingIntervalMs * 3);
      harness.detectChanges();
      expect(fetch).toHaveBeenCalledTimes(1);
      expect(page.textContent).toContain('Could not load the projects.');
    }));
  }

  it('#863: a failed first answer never reads as "no projects"', async () => {
    pollList.and.callFake((_, onError) => { onError!(new Error('down')); return NEVER; });
    const page = await open();
    harness.detectChanges();
    expect(page.textContent).toContain('Could not load the projects.');
    expect(page.querySelector('.empty-state')).toBeNull();
  });
});
