// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { HttpErrorResponse } from '@angular/common/http';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { MatDialog } from '@angular/material/dialog';
import { MatSnackBar } from '@angular/material/snack-bar';
import { provideRouter } from '@angular/router';
import { of, throwError } from 'rxjs';
import { ADMIN_USER, AuthStub, PERSON_USER } from '../../core/services/auth.fixtures';
import { AuthService } from '../../core/services/auth.service';
import { ProjectDetail, ProjectService } from '../../core/services/project.service';
import { ProjectCardComponent } from './project-card.component';
import { projectRow } from './project-card.fixtures';

describe('ProjectCardComponent (#863)', () => {
  let fixture: ComponentFixture<ProjectCardComponent>;
  let card: HTMLElement;
  let auth: AuthStub;
  let projects: jasmine.SpyObj<ProjectService>;
  let dialog: jasmine.Spy;
  let snack: jasmine.Spy;

  beforeEach(() => {
    auth = new AuthStub(PERSON_USER);
    projects = jasmine.createSpyObj('ProjectService', ['pauseProject', 'unpauseProject', 'delete']);
    dialog = jasmine.createSpy('open').and.returnValue({ afterClosed: () => of(true) });
    snack = jasmine.createSpy('open');
    TestBed.configureTestingModule({
      imports: [ProjectCardComponent, NoopAnimationsModule],
      providers: [
        provideRouter([]),
        { provide: AuthService, useValue: auth }, { provide: ProjectService, useValue: projects },
        { provide: MatDialog, useValue: { open: dialog } }, { provide: MatSnackBar, useValue: { open: snack } },
      ],
    });
  });

  function render(project: ProjectDetail, showPercent = false): void {
    fixture = TestBed.createComponent(ProjectCardComponent);
    fixture.componentRef.setInput('project', project);
    fixture.componentRef.setInput('showPercent', showPercent);
    fixture.detectChanges();
    card = fixture.nativeElement;
  }

  /** The entries of the opened menu by their text. */
  function openMenu(): Map<string, HTMLButtonElement> {
    card.querySelector<HTMLButtonElement>('.more-button')!.click();
    fixture.detectChanges();
    const items = document.querySelectorAll<HTMLButtonElement>('.mat-mdc-menu-panel button');
    return new Map(Array.from(items).map(item => [item.textContent!.trim(), item]));
  }

  it('#863: links to the project with its name as text, and has the menu outside the link', () => {
    render(projectRow('<img src=x onerror=alert(1)>', {}, { id: 'p1' }));
    const link = card.querySelector('a')!;
    expect(link.getAttribute('href')).toBe('/projects/p1');
    expect(link.textContent).toBe('<img src=x onerror=alert(1)>');
    expect(card.querySelector('img')).toBeNull();
    expect(link.querySelector('button')).toBeNull();
    expect(card.querySelector('.more-button')!.getAttribute('aria-label')).toBe('More for <img src=x onerror=alert(1)>');
  });

  it('#863: says the progress to a screen reader', () => {
    render(projectRow('Kitchen', { estimated_seconds_left: 600 }), true);
    const bar = card.querySelector('[role=progressbar]')!;
    expect(bar.getAttribute('aria-label')).toBe('Progress of Kitchen');
    expect(bar.getAttribute('aria-valuenow')).toBe('64');
    expect(bar.getAttribute('aria-valuetext')).toBe('Rendering, 154 of 240 frames, estimated 10 min left');
    expect(card.querySelector('.state')!.textContent).toBe('64%');
  });

  it('#863: a percentage never stands for a single image or a paused render', () => {
    render(projectRow('A', { kind: 'single', unit: 'image', done: 0, total: 1 }), true);
    expect(card.querySelector('.state')!.textContent).toBe('Rendering');
    render(projectRow('A', { state: 'paused' }), true);
    expect(card.querySelector('.state')!.textContent).toBe('Paused');
  });

  it('#863: shows the newest picture, and the stand-in when it cannot be loaded', () => {
    render(projectRow('Kitchen', { thumbnail: '/media/none.png' }));
    const img = card.querySelector('img')!;
    expect(img.alt).toBe('Newest picture of Kitchen');
    img.dispatchEvent(new Event('error'));
    fixture.detectChanges();
    expect(card.querySelector('img')).toBeNull();
    expect(card.querySelector('app-project-picture mat-icon')).not.toBeNull();
  });

  const owners: [string, string | null, string][] = [
    ['an admin sees the owner of another person\'s project', 'maya', ', by maya'], ['not on their own', 'admin', ''],
    ['nor without an owner', null, ''],
  ];
  for (const [what, owner, expected] of owners) {
    it(`#863: ${what}`, () => {
      auth.user = ADMIN_USER;
      render(projectRow('Kitchen', {}, { owner_username: owner }));
      expect(card.querySelector('.owner')?.textContent ?? '').toBe(expected);
    });
  }

  it('#863: the menu pauses or resumes and tells the page', () => {
    const project = projectRow('Kitchen', {}, { id: 'p1' });
    render(project);
    let changes = 0;
    fixture.componentInstance.changed.subscribe(() => changes++);
    projects.pauseProject.and.returnValue(of(project));
    openMenu().get('Pause')!.click();
    expect(projects.pauseProject).toHaveBeenCalledOnceWith('p1');
    expect(changes).toBe(1);
  });

  it('#863: a paused Unreal project offers Resume only to who may send Unreal work', () => {
    const project = projectRow('Episode', {}, { renderer: 'UNREAL', is_paused: true });
    render(project);
    expect([...openMenu().keys()]).toEqual(['Delete']);
    fixture.destroy();
    auth.user = { ...PERSON_USER, may_send_unreal: true };
    render(project);
    expect([...openMenu().keys()]).toEqual(['Resume', 'Delete']);
  });

  const answers: [string, UserCase, boolean, boolean][] = [
    ['deletes after the question, which names the owner to an admin', 'admin', true, true],
    ['does not name the owner to a person', 'person', true, true],
    ['deletes nothing when the question is refused', 'person', false, false],
  ];
  for (const [what, who, confirmed, deletes] of answers) {
    it(`#863: ${what}`, () => {
      auth.user = who === 'admin' ? ADMIN_USER : PERSON_USER;
      dialog.and.returnValue({ afterClosed: () => of(confirmed) });
      projects.delete.and.returnValue(of(undefined));
      render(projectRow('Kitchen', {}, { id: 'p1', owner_username: 'maya' }));
      let gone = 0;
      fixture.componentInstance.deleted.subscribe(() => gone++);
      openMenu().get('Delete')!.click();
      const message: string = dialog.calls.mostRecent().args[1].data.message;
      expect(message).toContain('"Kitchen"');
      expect(message.includes('maya')).toBe(who === 'admin');
      expect(projects.delete).toHaveBeenCalledTimes(deletes ? 1 : 0);
      expect(gone).toBe(deletes ? 1 : 0);
    });
  }

  const refusals: [string, unknown, string][] = [
    ['the server\'s reason', new HttpErrorResponse({ status: 409, error: { error: 'Still running.' } }), 'Still running.'],
    ['a general text without one', new HttpErrorResponse({ status: 404, error: {} }), 'Failed to delete project'],
  ];
  for (const [what, error, text] of refusals) {
    it(`#863: a refused delete shows ${what} and keeps the card`, () => {
      projects.delete.and.returnValue(throwError(() => error));
      render(projectRow('Kitchen'));
      let gone = 0;
      fixture.componentInstance.deleted.subscribe(() => gone++);
      openMenu().get('Delete')!.click();
      expect(snack).toHaveBeenCalledOnceWith(text, 'Dismiss', { duration: 5000 });
      expect(gone).toBe(0);
    });
  }
});

type UserCase = 'admin' | 'person';
