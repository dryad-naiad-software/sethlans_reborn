// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { AuthService } from '../../core/services/auth.service';
import { AuthStub, PERSON_USER } from '../../core/services/auth.fixtures';
import { Job, JobService } from '../../core/services/job.service';
import { TiledJobService } from '../../core/services/tiled-job.service';
import { AnimationService } from '../../core/services/animation.service';
import { ProjectJobActionsComponent } from './project-job-actions.component';
import { mapJobToRow } from './project-jobs-table.util';
import { makeJob } from './project-jobs-table.fixtures';

/** The job row actions for a person without the Unreal tick (UR-WEB-6). */
describe('ProjectJobActionsComponent by role (UR-WEB-6)', () => {
  let auth: AuthStub;

  beforeEach(() => {
    auth = new AuthStub(PERSON_USER);
    TestBed.configureTestingModule({
      imports: [ProjectJobActionsComponent, NoopAnimationsModule],
      providers: [
        { provide: AuthService, useValue: auth },
        { provide: JobService, useValue: {} },
        { provide: TiledJobService, useValue: {} },
        { provide: AnimationService, useValue: {} },
      ],
    });
  });

  function labels(job: Partial<Job>): string[] {
    const fixture = TestBed.createComponent(ProjectJobActionsComponent);
    fixture.componentInstance.row = mapJobToRow(makeJob(job));
    fixture.detectChanges();
    return Array.from(fixture.nativeElement.querySelectorAll('button'), (b: Element) => b.getAttribute('aria-label') ?? '');
  }

  const unreal: Partial<Job> = { renderer: 'UNREAL', unreal_kind: 'render' };

  it('UR-WEB-6: a Blender job keeps its priority button even with unreal_kind render', () => {
    expect(labels({ renderer: 'BLENDER', unreal_kind: 'render' })).toContain('Change priority');
  });

  it('UR-WEB-6: an Unreal job has no priority button without the tick', () => {
    expect(labels(unreal)).not.toContain('Change priority');
  });

  it('UR-WEB-6: Requeue of an Unreal job needs the tick; Cancel and Delete stay', () => {
    const shown = labels({ ...unreal, status: 'ERROR' });
    expect(shown).not.toContain('Requeue job');
    expect(shown).toContain('Delete job');
    expect(labels({ renderer: 'BLENDER', status: 'ERROR' })).toContain('Requeue job');
    auth.user = { ...PERSON_USER, may_send_unreal: true };
    expect(labels({ ...unreal, status: 'ERROR' })).toContain('Requeue job');
  });

  it('UR-WEB-6: Resume of an Unreal job needs the tick; Pause and Cancel stay', () => {
    const paused = { ...unreal, status: 'QUEUED' as const, is_paused: true };
    const shown = labels(paused);
    expect(shown).not.toContain('Resume job');
    expect(shown).toContain('Cancel job');
    const queued = labels({ ...unreal, status: 'QUEUED' });
    expect(queued).toContain('Pause job');
    auth.user = { ...PERSON_USER, may_send_unreal: true };
    expect(labels(paused)).toContain('Resume job');
  });
});
