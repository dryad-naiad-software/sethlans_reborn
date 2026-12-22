// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { provideRouter } from '@angular/router';
import { MatDialog } from '@angular/material/dialog';
import { of } from 'rxjs';
import { ProjectListComponent } from './project-list.component';
import { Project, ProjectService } from '../../core/services/project.service';
import { AuthService } from '../../core/services/auth.service';
import { ADMIN_USER, AuthStub, PERSON_USER } from '../../core/services/auth.fixtures';

const OWNED = {
  id: 'p1', name: 'Kitchen', renderer: 'BLENDER', blender_version: 1, engine_build: '',
  blender_version_details: { id: 1, major: 4, minor: 2, series: '4.2', resolved_version: '4.2.1', is_default: true,
    added_at: '2025-01-01T00:00:00Z', last_patch_check: null },
  created_at: '2025-06-01T00:00:00Z', owner_username: 'maya',
} as Project;

/** The owner of a project, with a real router so the table rows render (UR-WEB-6). */
describe('ProjectListComponent owner (UR-WEB-6)', () => {
  let auth: AuthStub;

  beforeEach(() => {
    auth = new AuthStub(PERSON_USER);
    const projects = jasmine.createSpyObj<ProjectService>('ProjectService', ['pollList', 'delete']);
    projects.pollList.and.returnValue(of([OWNED]));
    TestBed.configureTestingModule({
      imports: [ProjectListComponent, NoopAnimationsModule],
      providers: [
        provideRouter([]),
        { provide: AuthService, useValue: auth },
        { provide: ProjectService, useValue: projects },
      ],
    });
  });

  function render(): HTMLElement {
    const fixture = TestBed.createComponent(ProjectListComponent);
    fixture.detectChanges();
    fixture.detectChanges();
    return fixture.nativeElement;
  }

  it('UR-WEB-6: an admin sees the owner in the project row', () => {
    auth.user = ADMIN_USER;
    const page = render();
    expect(page.querySelector('td.owner')?.textContent).toContain('maya');
    expect(page.textContent).toContain('Owner');
  });

  it('UR-WEB-6: a person sees the row without an owner', () => {
    const page = render();
    expect(page.querySelector('td.mat-column-name')?.textContent).toContain('Kitchen');
    expect(page.querySelector('td.owner')).toBeNull();
  });

  it('UR-WEB-6: the delete dialog names the owner for an admin only', () => {
    const fixture = TestBed.createComponent(ProjectListComponent);
    const open = spyOn(fixture.debugElement.injector.get(MatDialog), 'open').and.returnValue({ afterClosed: () => of(false) } as never);
    auth.user = ADMIN_USER;
    fixture.componentInstance.confirmDelete(OWNED);
    expect((open.calls.mostRecent().args[1]!.data as { message: string }).message).toContain('maya');
    auth.user = PERSON_USER;
    fixture.componentInstance.confirmDelete(OWNED);
    expect((open.calls.mostRecent().args[1]!.data as { message: string }).message).not.toContain('maya');
  });
});
