// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { SimpleChange } from '@angular/core';
import { By } from '@angular/platform-browser';
import { of } from 'rxjs';
import { ProjectJobActionsComponent } from './project-job-actions.component';
import { ProjectJobsTableComponent } from './project-jobs-table.component';
import { JobService } from '../../core/services/job.service';
import { TiledJobService } from '../../core/services/tiled-job.service';
import { AnimationService } from '../../core/services/animation.service';
import { SequenceService } from '../../core/services/sequence.service';
import { mapJobToRow } from './project-jobs-table.util';
import { makeAnimation, makeJob, makeTiledJob } from './project-jobs-table.fixtures';
import { AuthService } from '../../core/services/auth.service';
import { AuthStub } from '../../core/services/auth.fixtures';

describe('ProjectJobsTableComponent priority (PR-7)', () => {
  let fixture: ComponentFixture<ProjectJobsTableComponent>;
  let jobs: jasmine.SpyObj<JobService>;

  beforeEach(async () => {
    jobs = jasmine.createSpyObj('JobService', ['list']);
    const tiled = jasmine.createSpyObj('TiledJobService', ['list']);
    const animations = jasmine.createSpyObj('AnimationService', ['list']);
    jobs.list.and.returnValue(of([makeJob({ priority: 3 })]));
    tiled.list.and.returnValue(of([makeTiledJob({ priority: 0 })]));
    animations.list.and.returnValue(of([makeAnimation({ priority: 2 })]));
    await TestBed.configureTestingModule({
      imports: [ProjectJobsTableComponent, NoopAnimationsModule],
      providers: [
        { provide: AuthService, useValue: new AuthStub() },
        { provide: JobService, useValue: jobs }, { provide: TiledJobService, useValue: tiled },
        { provide: AnimationService, useValue: animations }, { provide: SequenceService, useValue: {} },
      ],
    }).compileComponents();
    fixture = TestBed.createComponent(ProjectJobsTableComponent);
    fixture.componentInstance.projectId = 'proj-uuid';
    fixture.componentInstance.ngOnChanges({ projectId: new SimpleChange('', 'proj-uuid', true) });
    fixture.detectChanges();
  });

  it('shows the priority word of each row (PR-7)', () => {
    const cells = Array.from(fixture.nativeElement.querySelectorAll('td.priority-cell'))
      .map(c => (c as HTMLElement).textContent?.trim());
    expect(cells.sort()).toEqual(['High', 'Low', 'Urgent']);
  });

  it('offers Priority... on active rows (PR-7)', () => {
    // QUEUED single, DONE tiled (none), RENDERING animation
    expect(fixture.nativeElement.querySelectorAll('.priority-button').length).toBe(2);
  });

  it('reloads the rows after a priority change (PR-7)', () => {
    jobs.list.calls.reset();
    fixture.debugElement.query(By.directive(ProjectJobActionsComponent))
      .componentInstance.priorityChanged.emit();
    expect(jobs.list).toHaveBeenCalledTimes(1);
  });

  it('offers it only for standalone jobs and parents, not pieces, pilots or shots jobs (PR-7)', () => {
    const piece = mapJobToRow(makeJob({ sequence_submission: 4, unreal_kind: 'render' }));
    const pilot = mapJobToRow(makeJob({ unreal_kind: 'pilot' }));
    const shots = mapJobToRow(makeJob({ unreal_kind: 'shots' }));
    const plain = mapJobToRow(makeJob({ unreal_kind: 'render' }));
    expect([piece.standalone, pilot.standalone, shots.standalone, plain.standalone])
      .toEqual([false, false, false, true]);
    const actions = TestBed.createComponent(ProjectJobActionsComponent);
    actions.componentInstance.row = piece;
    actions.detectChanges();
    expect(actions.nativeElement.querySelector('.priority-button')).toBeNull();
  });
});
