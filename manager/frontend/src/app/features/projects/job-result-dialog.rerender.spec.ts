// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { MAT_DIALOG_DATA, MatDialogRef } from '@angular/material/dialog';
import { AuthService } from '../../core/services/auth.service';
import { ADMIN_USER, AuthStub, PERSON_USER } from '../../core/services/auth.fixtures';
import { Job, JobService } from '../../core/services/job.service';
import { AnimationService } from '../../core/services/animation.service';
import { JobResultDialogComponent } from './job-result-dialog.component';
import { makeJob } from './project-jobs-table.fixtures';

describe('JobResultDialogComponent Re-render (UR-WEB-6)', () => {
  function hasRerender(user: typeof PERSON_USER, job: Partial<Job>): boolean {
    TestBed.resetTestingModule();
    TestBed.configureTestingModule({
      imports: [JobResultDialogComponent, NoopAnimationsModule],
      providers: [
        { provide: AuthService, useValue: new AuthStub(user) },
        { provide: MAT_DIALOG_DATA, useValue: { type: 'single', job: makeJob({ status: 'DONE', ...job }) } },
        { provide: MatDialogRef, useValue: jasmine.createSpyObj('MatDialogRef', ['close']) },
        { provide: JobService, useValue: jasmine.createSpyObj('JobService', ['list']) },
        { provide: AnimationService, useValue: jasmine.createSpyObj('AnimationService', ['downloadUrl', 'pollVideos']) },
      ],
    });
    const fixture = TestBed.createComponent(JobResultDialogComponent);
    fixture.detectChanges();
    return (fixture.nativeElement.textContent as string).includes('Re-render');
  }

  it('UR-WEB-6: a person has no Re-render on an Unreal job, but has it on a Blender job', () => {
    expect(hasRerender(PERSON_USER, { renderer: 'UNREAL' })).toBeFalse();
    expect(hasRerender(PERSON_USER, { renderer: 'BLENDER', unreal_kind: 'render' })).toBeTrue();
  });

  it('UR-WEB-6: an admin has Re-render on an Unreal job', () => {
    expect(hasRerender(ADMIN_USER, { renderer: 'UNREAL' })).toBeTrue();
  });
});
