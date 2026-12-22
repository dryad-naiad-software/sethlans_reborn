// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { MatDialog } from '@angular/material/dialog';
import { MatSnackBar } from '@angular/material/snack-bar';
import { HttpErrorResponse } from '@angular/common/http';
import { of, throwError } from 'rxjs';
import { JobService } from '../../core/services/job.service';
import { TiledJobService } from '../../core/services/tiled-job.service';
import { AnimationService } from '../../core/services/animation.service';
import { SequenceService } from '../../core/services/sequence.service';
import { PriorityButtonComponent, PriorityTarget } from './priority-button.component';
import { AuthService } from '../../core/services/auth.service';
import { ADMIN_USER, AuthStub, PERSON_USER } from '../../core/services/auth.fixtures';

describe('PriorityButtonComponent (PR-7)', () => {
  const answer = of({ priority: 3 as const, updated_jobs: 1 });
  let jobs: jasmine.SpyObj<JobService>;
  let tiled: jasmine.SpyObj<TiledJobService>;
  let animations: jasmine.SpyObj<AnimationService>;
  let sequences: jasmine.SpyObj<SequenceService>;
  let dialogOpen: jasmine.Spy;
  let snackOpen: jasmine.Spy;

  function setup(kind: PriorityTarget, id: number | string, chosen: unknown, failure?: HttpErrorResponse) {
    jobs = jasmine.createSpyObj('JobService', ['setPriority']);
    tiled = jasmine.createSpyObj('TiledJobService', ['setPriority']);
    animations = jasmine.createSpyObj('AnimationService', ['setPriority']);
    sequences = jasmine.createSpyObj('SequenceService', ['setPriority']);
    for (const s of [jobs, tiled, animations, sequences]) s.setPriority.and.returnValue(answer);
    if (failure) jobs.setPriority.and.returnValue(throwError(() => failure));
    TestBed.configureTestingModule({
      imports: [PriorityButtonComponent, NoopAnimationsModule],
      providers: [
        { provide: AuthService, useValue: new AuthStub() },
        { provide: JobService, useValue: jobs }, { provide: TiledJobService, useValue: tiled },
        { provide: AnimationService, useValue: animations }, { provide: SequenceService, useValue: sequences },
      ],
    });
    dialogOpen = spyOn(TestBed.inject(MatDialog), 'open').and.returnValue({ afterClosed: () => of(chosen) } as never);
    snackOpen = spyOn(TestBed.inject(MatSnackBar), 'open');
    const fixture = TestBed.createComponent(PriorityButtonComponent);
    fixture.componentInstance.kind = kind;
    fixture.componentInstance.id = id;
    fixture.componentInstance.name = 'Shot';
    fixture.componentInstance.current = 2;
    const changed = jasmine.createSpy('changed');
    fixture.componentInstance.changed.subscribe(changed);
    fixture.detectChanges();
    fixture.nativeElement.querySelector('.priority-button').click();
    return { changed };
  }

  it('opens the dialog with the current priority and posts a job priority, then reloads (PR-7)', () => {
    const { changed } = setup('job', 5, 3);
    expect(dialogOpen.calls.mostRecent().args[1]).toEqual({ data: { name: 'Shot', current: 2 } });
    expect(jobs.setPriority).toHaveBeenCalledWith(5, 3);
    expect(changed).toHaveBeenCalled();
  });

  it('posts to the service of each kind (PR-7)', () => {
    setup('tiled', 'abc', 0);
    expect(tiled.setPriority).toHaveBeenCalledWith('abc', 0);
    TestBed.resetTestingModule();
    setup('animation', 4, 1);
    expect(animations.setPriority).toHaveBeenCalledWith(4, 1);
    TestBed.resetTestingModule();
    setup('sequence', 9, 2);
    expect(sequences.setPriority).toHaveBeenCalledWith(9, 2);
  });

  it('posts nothing when the dialog is canceled (PR-7)', () => {
    const { changed } = setup('job', 5, null);
    expect(jobs.setPriority).not.toHaveBeenCalled();
    expect(changed).not.toHaveBeenCalled();
  });

  it('shows the server detail on a 409 and does not reload (PR-7)', () => {
    const detail = "This job belongs to animation 'Walk'; set the priority there.";
    const { changed } = setup('job', 5, 3, new HttpErrorResponse({ status: 409, error: { detail } }));
    expect(snackOpen.calls.mostRecent().args[0]).toBe(detail);
    expect(changed).not.toHaveBeenCalled();
  });

  it('shows the field message on a 400 (PR-7)', () => {
    setup('job', 5, 3, new HttpErrorResponse({ status: 400, error: { priority: ['"4" is not a valid choice.'] } }));
    expect(snackOpen.calls.mostRecent().args[0]).toBe('"4" is not a valid choice.');
  });
});

describe('PriorityButtonComponent by role (UR-WEB-6)', () => {
  function render(user: typeof PERSON_USER, current: 0 | 1 | 2 | 3): HTMLElement {
    TestBed.configureTestingModule({
      imports: [PriorityButtonComponent, NoopAnimationsModule],
      providers: [{ provide: AuthService, useValue: new AuthStub(user) }],
    });
    const fixture = TestBed.createComponent(PriorityButtonComponent);
    fixture.componentInstance.kind = 'job';
    fixture.componentInstance.id = 1;
    fixture.componentInstance.current = current;
    fixture.detectChanges();
    return fixture.nativeElement;
  }

  it('UR-WEB-6: a person has no priority button on High work', () => {
    expect(render(PERSON_USER, 2).querySelector('.priority-button')).toBeNull();
  });

  it('UR-WEB-6: an admin has the priority button on Urgent work', () => {
    expect(render(ADMIN_USER, 3).querySelector('.priority-button')).not.toBeNull();
  });

  it('UR-WEB-6: Unreal work and sequence versions need the Unreal tick', () => {
    const shown = (user: typeof PERSON_USER, kind: PriorityTarget, unreal: boolean): boolean => {
      TestBed.resetTestingModule();
      TestBed.configureTestingModule({
        imports: [PriorityButtonComponent, NoopAnimationsModule],
        providers: [{ provide: AuthService, useValue: new AuthStub(user) }],
      });
      const f = TestBed.createComponent(PriorityButtonComponent);
      f.componentInstance.kind = kind;
      f.componentInstance.id = 1;
      f.componentInstance.unreal = unreal;
      f.detectChanges();
      return f.nativeElement.querySelector('.priority-button') !== null;
    };
    const ticked = { ...PERSON_USER, may_send_unreal: true };
    expect([shown(PERSON_USER, 'sequence', false), shown(ticked, 'sequence', false), shown(ADMIN_USER, 'sequence', false)])
      .toEqual([false, true, true]);
    expect([shown(PERSON_USER, 'job', true), shown(ticked, 'job', true), shown(PERSON_USER, 'job', false)])
      .toEqual([false, true, true]);
  });

  it('UR-WEB-6: a priority_admin_only refusal shows its detail through the snackbar', () => {
    const detail = 'Only an admin may set High or Urgent.';
    TestBed.resetTestingModule();
    const jobs = jasmine.createSpyObj('JobService', ['setPriority']);
    jobs.setPriority.and.returnValue(throwError(() => new HttpErrorResponse({
      status: 403, error: { code: 'priority_admin_only', detail } })));
    TestBed.configureTestingModule({
      imports: [PriorityButtonComponent, NoopAnimationsModule],
      providers: [{ provide: AuthService, useValue: new AuthStub(PERSON_USER) }, { provide: JobService, useValue: jobs }],
    });
    spyOn(TestBed.inject(MatDialog), 'open').and.returnValue({ afterClosed: () => of(1) } as never);
    const snack = spyOn(TestBed.inject(MatSnackBar), 'open');
    const f = TestBed.createComponent(PriorityButtonComponent);
    f.componentInstance.kind = 'job';
    f.componentInstance.id = 1;
    f.detectChanges();
    f.nativeElement.querySelector('.priority-button').click();
    expect(snack.calls.mostRecent().args[0]).toBe(detail);
  });
});
