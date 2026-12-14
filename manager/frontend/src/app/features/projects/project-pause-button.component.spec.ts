// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { MatSnackBar } from '@angular/material/snack-bar';
import { HttpErrorResponse } from '@angular/common/http';
import { of, Subject, throwError } from 'rxjs';
import { ProjectDetail, ProjectService } from '../../core/services/project.service';
import { ProjectPauseButtonComponent } from './project-pause-button.component';

describe('ProjectPauseButtonComponent (PP-6)', () => {
  const answer = { id: 'p1', is_paused: true } as ProjectDetail;
  let projects: jasmine.SpyObj<ProjectService>;
  let snackOpen: jasmine.Spy;

  function setup(paused: boolean) {
    projects = jasmine.createSpyObj('ProjectService', ['pauseProject', 'unpauseProject']);
    snackOpen = jasmine.createSpy('open');
    TestBed.configureTestingModule({
      imports: [ProjectPauseButtonComponent, NoopAnimationsModule],
      providers: [{ provide: ProjectService, useValue: projects }],
    });
    TestBed.overrideProvider(MatSnackBar, { useValue: { open: snackOpen } });
    const fixture = TestBed.createComponent(ProjectPauseButtonComponent);
    fixture.componentRef.setInput('projectId', 'p1');
    fixture.componentRef.setInput('paused', paused);
    fixture.detectChanges();
    const button = fixture.nativeElement.querySelector('button') as HTMLButtonElement;
    return { fixture, button, component: fixture.componentInstance };
  }

  it('PP-6: an unpaused project shows Pause and clicking pauses it, emitting the project', () => {
    const { button, component } = setup(false);
    projects.pauseProject.and.returnValue(of(answer));
    const emitted: ProjectDetail[] = [];
    component.projectChange.subscribe(p => emitted.push(p));
    expect(button.textContent).toContain('Pause');
    button.click();
    expect(projects.pauseProject).toHaveBeenCalledWith('p1');
    expect(emitted).toEqual([answer]);
  });

  it('PP-6: a paused project shows Resume and clicking resumes it', () => {
    const { button } = setup(true);
    projects.unpauseProject.and.returnValue(of({ ...answer, is_paused: false }));
    expect(button.textContent).toContain('Resume');
    button.click();
    expect(projects.unpauseProject).toHaveBeenCalledWith('p1');
  });

  it('PP-6: a 409 shows the server error text and asks the page to reload', () => {
    const { button, component } = setup(false);
    projects.pauseProject.and.returnValue(throwError(() =>
      new HttpErrorResponse({ status: 409, error: { error: 'Project is already paused.' } })));
    let reloads = 0;
    component.reload.subscribe(() => reloads++);
    button.click();
    expect(snackOpen.calls.mostRecent().args[0]).toBe('Project is already paused.');
    expect(reloads).toBe(1);
  });

  it('PP-6: another failure shows a fallback message and does not reload', () => {
    const { button, component } = setup(true);
    projects.unpauseProject.and.returnValue(throwError(() => new HttpErrorResponse({ status: 500 })));
    let reloads = 0;
    component.reload.subscribe(() => reloads++);
    button.click();
    expect(snackOpen.calls.mostRecent().args[0]).toBe('Failed to resume project');
    expect(reloads).toBe(0);
  });

  it('PP-6: the button is disabled while the request runs and enabled again after an error', () => {
    const { fixture, button } = setup(false);
    const inFlight = new Subject<ProjectDetail>();
    projects.pauseProject.and.returnValue(inFlight);
    button.click();
    fixture.detectChanges();
    expect(button.disabled).toBeTrue();
    inFlight.error(new HttpErrorResponse({ status: 500 }));
    fixture.detectChanges();
    expect(button.disabled).toBeFalse();
  });
});
