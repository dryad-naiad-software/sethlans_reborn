// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { HttpErrorResponse } from '@angular/common/http';
import { signal } from '@angular/core';
import { ComponentFixture, TestBed, fakeAsync, tick } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { provideRouter } from '@angular/router';
import { NEVER, Subject, of, throwError } from 'rxjs';
import { environment } from '../../../environments/environment';
import { ADMIN_USER, AuthStub, PERSON_USER } from '../../core/services/auth.fixtures';
import { AuthService } from '../../core/services/auth.service';
import { EnrollmentKeyNoticeService } from '../../core/services/enrollment-key-notice.service';
import { FarmSummary, FarmSummaryService } from '../../core/services/farm-summary.service';
import { AdminNotification, NotificationService } from '../../core/services/notification.service';
import { PollErrorHandler, poll } from '../../core/services/polling.util';
import { ProjectService } from '../../core/services/project.service';
import { ViewportService } from '../../core/services/viewport.service';
import { Worker, WorkerService } from '../../core/services/worker.service';
import { ProjectCardComponent } from '../../shared/project-card/project-card.component';
import { projectRow } from '../../shared/project-card/project-card.fixtures';
import { DashboardComponent } from './dashboard.component';
import { aheadText } from './farm-summary.util';
import { HomeDataService, HomeProjects } from './home-data.service';

const SUMMARY: FarmSummary = { machines_online: 4, machines_busy: 3, jobs_ahead: 12, queue_paused: false };
const HOME: HomeProjects = {
  active: [projectRow('Kitchen')], waiting: 0, done: [projectRow('Bottles', { state: 'done' })],
  failed: [projectRow('Harbour', { state: 'failed', failed: 3, total: 480 })],
};
const NOTHING: HomeProjects = { active: [], waiting: 0, done: [], failed: [] };
/** A farm of so many machines that render. */
const farmOf = (count: number): Worker[] =>
  Array.from({ length: count }, (_, i) => ({ id: i, uuid: `u${i}`, name: 'Box', status: 'RENDERING' }) as Worker);
const alert = (id: number, patch: Partial<AdminNotification> = {}): AdminNotification => ({
  id, kind: 'worker_pending', message: '', worker_name: 'Attic PC', user_name: '', previous_name: null, link: '/workers/x',
  worker_uuid: null, created_at: '2026-01-01T00:00:00Z', acknowledged_at: null, acknowledged: false, ...patch,
});

describe('DashboardComponent (#863)', () => {
  const phone = signal(false);
  let fixture: ComponentFixture<DashboardComponent>;
  let auth: AuthStub;
  let data: jasmine.SpyObj<HomeDataService>;
  let workers: jasmine.SpyObj<WorkerService>;
  let farm: jasmine.SpyObj<FarmSummaryService>;
  let notifications: { unread: ReturnType<typeof signal<number>>; latest: jasmine.Spy; acknowledge: jasmine.Spy; refresh: jasmine.Spy };

  beforeEach(() => {
    phone.set(false);
    auth = new AuthStub(ADMIN_USER);
    data = jasmine.createSpyObj('HomeDataService', ['pollProjects']);
    workers = jasmine.createSpyObj('WorkerService', ['pollList']);
    data.pollProjects.and.returnValue(of(HOME));
    workers.pollList.and.returnValue(of(farmOf(1)));
    farm = jasmine.createSpyObj('FarmSummaryService', ['pollSummary']);
    farm.pollSummary.and.returnValue(of(SUMMARY));
    notifications = {
      unread: signal(0), latest: jasmine.createSpy().and.returnValue(of([])),
      acknowledge: jasmine.createSpy().and.returnValue(of({})), refresh: jasmine.createSpy(),
    };
    TestBed.configureTestingModule({
      imports: [DashboardComponent],
      providers: [
        provideRouter([{ path: '**', component: DashboardComponent }]),
        { provide: AuthService, useValue: auth }, { provide: HomeDataService, useValue: data },
        { provide: WorkerService, useValue: workers },
        { provide: FarmSummaryService, useValue: farm }, { provide: NotificationService, useValue: notifications },
        { provide: ProjectService, useValue: {} }, { provide: ViewportService, useValue: { phone, wide: signal(true) } },
        { provide: EnrollmentKeyNoticeService, useValue: { get: () => of({ show: true, enrollment_key: 'KEY' }) } },
      ],
    });
  });

  function render(): HTMLElement {
    fixture = TestBed.createComponent(DashboardComponent);
    fixture.detectChanges();
    fixture.detectChanges();
    return fixture.nativeElement;
  }
  const titles = (page: HTMLElement): string[] => Array.from(page.querySelectorAll('h2')).map(title => title.textContent!);

  it('#863: an admin sees every section, the key notice below what needs a look, and one request for machines', () => {
    const page = render();
    expect(titles(page)).toEqual(['Needs a look', 'Rendering now', 'Just finished', 'Machines']);
    expect(page.querySelector('.sentence')!.textContent).toBe('1 project is rendering on 1 machine.');
    const look = page.querySelector('app-needs-a-look')!;
    expect(look.compareDocumentPosition(page.querySelector('mat-card')!)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect(farm.pollSummary).not.toHaveBeenCalled();
  });

  it('#863: a person gets the farm summary and never asks for machines or alerts', () => {
    auth.user = PERSON_USER;
    notifications.unread.set(3);
    const page = render();
    expect(titles(page)).toEqual(['Needs a look', 'Rendering now', 'Just finished', 'The farm']);
    expect(page.querySelector('app-farm-summary')!.textContent).toContain('3 of 4 machines busy');
    expect(page.querySelector('.sentence')!.textContent).toBe('1 of your projects is rendering.');
    expect(workers.pollList).not.toHaveBeenCalled();
    expect(notifications.latest).not.toHaveBeenCalled();
    expect(page.querySelector('mat-card')).toBeNull();
  });

  it('#863: a phone leaves the machines to their own page and has no button for a new project', () => {
    phone.set(true);
    const page = render();
    expect(titles(page)).toEqual(['Needs a look', 'Rendering now', 'Just finished']);
    expect(workers.pollList).not.toHaveBeenCalled();
    expect(page.querySelector('.sentence')!.textContent).toBe('1 project is rendering on 3 machines.');
    expect(page.querySelector('.new-project')).toBeNull();
  });

  it('#902: a failed project of somebody else names its owner', () => {
    const failed = ['ana', ADMIN_USER.username].map(owner_username => projectRow('Harbour', { state: 'failed' }, { owner_username }));
    data.pollProjects.and.returnValue(of({ ...NOTHING, failed }));
    const owners = Array.from(render().querySelectorAll('app-needs-a-look li')).map(row => row.querySelector('.owner')?.textContent);
    expect(owners).toEqual([', by ana', undefined]);
  });

  it('#863: a section with nothing in it is not shown', () => {
    data.pollProjects.and.returnValue(of(NOTHING));
    workers.pollList.and.returnValue(of(farmOf(0)));
    const page = render();
    expect(titles(page)).toEqual([]);
    expect(page.querySelector('.sentence')!.textContent).toBe('Nothing is rendering.');
  });

  it('#863: waits for the first answer, and says when it fails', () => {
    let fail!: PollErrorHandler;
    data.pollProjects.and.callFake(onError => { fail = onError!; return NEVER; });
    const page = render();
    expect(page.querySelector('mat-spinner')).not.toBeNull();
    expect(page.querySelector('.sentence')!.textContent).toBe('');
    fail(new Error('down'));
    fixture.detectChanges();
    expect(page.querySelector('mat-spinner')).toBeNull();
    expect(page.querySelector('.sentence')!.textContent).toBe('Could not load the projects.');
  });

  it('#863: a refresh keeps the cards that render in their places', () => {
    const answers = new Subject<HomeProjects>();
    data.pollProjects.and.returnValue(answers);
    const page = render();
    for (const names of [['A', 'B'], ['B', 'A']]) {
      answers.next({ ...NOTHING, active: names.map(name => projectRow(name)) });
      fixture.detectChanges();
    }
    expect(Array.from(page.querySelectorAll('.name')).map(name => name.textContent)).toEqual(['A', 'B']);
  });

  /** The page with two cards, the focus on the second one's menu button. */
  function onSecondCard(answers: Subject<HomeProjects>) {
    data.pollProjects.and.returnValue(answers);
    const page = render();
    answers.next({ ...NOTHING, active: [projectRow('Kitchen'), projectRow('Harbour')] });
    fixture.detectChanges();
    const more = page.querySelectorAll<HTMLElement>('app-project-card-menu button')[1];
    more.focus();
    const card: ProjectCardComponent = fixture.debugElement.queryAll(By.directive(ProjectCardComponent))[1].componentInstance;
    return { page, more, card };
  }

  it('#863: after Delete the focus is on the heading', () => {
    const { page, card } = onSecondCard(new Subject());
    card.deleted.emit();
    expect(document.activeElement).toBe(page.querySelector('h1'));
    expect(data.pollProjects).toHaveBeenCalledTimes(2);
  });

  it('#863: after Pause the focus goes to the heading only when the card has gone', () => {
    const answers = new Subject<HomeProjects>();
    const { page, more, card } = onSecondCard(answers);
    card.changed.emit();
    answers.next({ ...NOTHING, active: [projectRow('Kitchen'), projectRow('Harbour')] });
    fixture.detectChanges();
    expect(document.activeElement).toBe(more);

    // Its last running frame ends later, so an ordinary refresh takes the card away.
    answers.next({ ...NOTHING, active: [projectRow('Kitchen')] });
    TestBed.tick();
    fixture.detectChanges();
    expect(more.isConnected).toBeFalse();
    expect(document.activeElement).toBe(page.querySelector('h1'));
  });

  for (const status of [401, 403]) {
    it(`#863: a ${status} ends the polling and says so`, fakeAsync(() => {
      const refused = () => throwError(() => new HttpErrorResponse({ status }));
      const projects = jasmine.createSpy().and.callFake(refused);
      const machines = jasmine.createSpy().and.callFake(refused);
      data.pollProjects.and.callFake(onError => poll<HomeProjects>(projects, onError));
      workers.pollList.and.callFake(() => poll<Worker[]>(machines));
      const page = render();
      tick(environment.pollingIntervalMs * 3);
      fixture.detectChanges();
      expect(projects).toHaveBeenCalledTimes(1);
      expect(machines).toHaveBeenCalledTimes(1);
      expect(page.querySelector('.sentence')!.textContent).toBe('Could not load the projects.');
    }));
  }

  it('#863: lists the failed projects and the unread alerts; looking at an alert reads it', () => {
    notifications.unread.set(2);
    notifications.latest.and.returnValue(of([
      alert(1), alert(2, { acknowledged: true, worker_name: 'Read one' }),
      alert(3, { kind: 'user_pending', user_name: '<b>newbie</b>', worker_name: '', link: '//evil.example' }),
    ]));
    const page = render();
    const rows = Array.from(page.querySelectorAll('app-needs-a-look li'));
    expect(rows.map(row => Array.from(row.querySelectorAll('div > div')).map(part => part.textContent))).toEqual([
      ['Harbour', '3 of 480 frames failed'], ['Attic PC', 'waiting for approval'], ['<b>newbie</b>', 'asks for an account'],
    ]);
    const looks = Array.from(page.querySelectorAll<HTMLAnchorElement>('a.look'));
    expect(looks.map(look => look.getAttribute('href'))).toEqual(['/projects/harbour', '/workers/x', '/workers']);
    expect(looks[1].getAttribute('aria-label')).toBe('Look at Attic PC');
    looks[1].click();
    expect(notifications.acknowledge).toHaveBeenCalledOnceWith(1);
    expect(notifications.refresh).toHaveBeenCalled();
  });

  it('#863: long lists end with the way to the rest', () => {
    data.pollProjects.and.returnValue(of({ ...NOTHING, failed: 'ABCDEF'.split('').map(name => projectRow(name, { state: 'failed' })) }));
    workers.pollList.and.returnValue(of(farmOf(12)));
    const page = render();
    expect(page.querySelectorAll('app-needs-a-look .look').length).toBe(5);
    expect(page.querySelector('.all-failed')!.getAttribute('href')).toBe('/projects?state=failed');
    expect(page.querySelector('app-machines-panel a')!.textContent).toBe('All 12 machines');
  });

  it('#863: says so when the whole queue is paused or no machine is online', () => {
    auth.user = PERSON_USER;
    farm.pollSummary.and.returnValue(of({ ...SUMMARY, machines_online: 0, queue_paused: true }));
    const text = render().querySelector('app-farm-summary')!.textContent;
    expect(text).toContain('No machine is online');
    expect(text).toContain('The whole queue is paused');
  });

  const ahead: [number | null, string][] = [
    [null, 'Nothing of yours is waiting.'], [0, 'Yours is next.'], [1, 'About 1 picture ahead of yours'],
    [1000, 'About 1,000 pictures ahead of yours'], [1001, 'More than 1,000 pictures ahead of yours'],
  ];
  for (const [jobs, text] of ahead) {
    it(`#863: the place in the queue: "${text}"`, () => {
      expect(aheadText({ ...SUMMARY, jobs_ahead: jobs })).toBe(text);
    });
  }
});
