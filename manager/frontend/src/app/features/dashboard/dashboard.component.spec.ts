// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { NEVER, of } from 'rxjs';
import { AuthService } from '../../core/services/auth.service';
import { ADMIN_USER, AuthStub, PERSON_USER } from '../../core/services/auth.fixtures';
import { EnrollmentKeyNoticeService } from '../../core/services/enrollment-key-notice.service';
import { FarmSummary, FarmSummaryService } from '../../core/services/farm-summary.service';
import { Project, ProjectService } from '../../core/services/project.service';
import { StatsService } from '../../core/services/stats.service';
import { DashboardComponent } from './dashboard.component';
import { jobsAheadText } from './farm-summary.util';

const SUMMARY: FarmSummary = { machines_online: 4, machines_busy: 3, jobs_ahead: 12, queue_paused: false };
const PROJECT = { id: 'p1', name: 'Kitchen', renderer: 'BLENDER' } as Project;
const STATS = {
  totalProjects: 2, queuedJobs: 1, activeJobs: 1, completedJobs: 3, errorJobs: 0, totalWorkers: 2, activeWorkers: 1,
};

describe('DashboardComponent', () => {
  let fixture: ComponentFixture<DashboardComponent>;
  let auth: AuthStub;
  let stats: jasmine.SpyObj<StatsService>;
  let summary: jasmine.SpyObj<FarmSummaryService>;
  let projects: jasmine.SpyObj<ProjectService>;

  beforeEach(() => {
    auth = new AuthStub(PERSON_USER);
    stats = jasmine.createSpyObj('StatsService', ['pollStats']);
    stats.pollStats.and.returnValue(of(STATS));
    summary = jasmine.createSpyObj('FarmSummaryService', ['pollSummary']);
    summary.pollSummary.and.returnValue(of(SUMMARY));
    projects = jasmine.createSpyObj('ProjectService', ['pollList']);
    projects.pollList.and.returnValue(of([PROJECT]));
    const notices = jasmine.createSpyObj('EnrollmentKeyNoticeService', ['get', 'dismiss']);
    notices.get.and.returnValue(NEVER);
    TestBed.configureTestingModule({
      imports: [DashboardComponent],
      providers: [
        provideRouter([]),
        { provide: AuthService, useValue: auth },
        { provide: StatsService, useValue: stats },
        { provide: FarmSummaryService, useValue: summary },
        { provide: ProjectService, useValue: projects },
        { provide: EnrollmentKeyNoticeService, useValue: notices },
      ],
    });
  });

  function render(): string {
    fixture = TestBed.createComponent(DashboardComponent);
    fixture.detectChanges();
    return fixture.nativeElement.textContent;
  }

  function withSummary(patch: Partial<FarmSummary>): string {
    summary.pollSummary.and.returnValue(of({ ...SUMMARY, ...patch }));
    return render();
  }

  it('UR-WEB-2: a person gets the farm summary and their own projects, and no stats call', () => {
    const text = render();
    expect(stats.pollStats).not.toHaveBeenCalled();
    expect(summary.pollSummary).toHaveBeenCalled();
    expect(text).toContain('3 / 4');
    expect(text).not.toContain('paused');
    expect(fixture.nativeElement.querySelector('.project-link').textContent).toContain('Kitchen');
  });

  it('UR-WEB-2: an admin keeps the stats dashboard and the stats call', () => {
    auth.user = ADMIN_USER;
    const text = render();
    expect(stats.pollStats).toHaveBeenCalled();
    expect(summary.pollSummary).not.toHaveBeenCalled();
    expect(text).toContain('Workers Online');
  });

  it('UR-FS-2: says "about N jobs ahead"', () => {
    expect(withSummary({ jobs_ahead: 12 })).toContain('About 12 jobs ahead of yours');
  });

  it('UR-FS-2: says "more than 1,000" at the stop', () => {
    expect(withSummary({ jobs_ahead: 1001 })).toContain('More than 1,000 jobs ahead of yours');
    expect(jobsAheadText({ ...SUMMARY, jobs_ahead: 1000 })).toBe('About 1,000 jobs ahead of yours');
  });

  it('UR-FS-2: says "Yours is next." at zero jobs ahead and "About 1 job" at one', () => {
    expect(withSummary({ jobs_ahead: 0 })).toContain('Yours is next.');
    expect(jobsAheadText({ ...SUMMARY, jobs_ahead: 1 })).toBe('About 1 job ahead of yours');
  });

  it('UR-WEB-2: shows a loading state, not "No projects yet.", before the first answers', () => {
    summary.pollSummary.and.returnValue(NEVER);
    projects.pollList.and.returnValue(NEVER);
    const text = render();
    expect(fixture.nativeElement.querySelectorAll('mat-spinner').length).toBe(2);
    expect(text).not.toContain('No projects yet.');
    expect(text).not.toContain('No work queued.');
  });

  it('UR-FS-2: says no work queued when jobs_ahead is null', () => {
    const text = withSummary({ jobs_ahead: null });
    expect(text).toContain('No work queued.');
    expect(text).not.toContain('ahead');
  });

  it('UR-FS-2: says so when the whole queue is paused', () => {
    expect(withSummary({ queue_paused: true })).toContain('The whole queue is paused');
  });
});
