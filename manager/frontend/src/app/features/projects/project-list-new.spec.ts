// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Location } from '@angular/common';
import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { MatDialog, MatDialogRef } from '@angular/material/dialog';
import { Router, provideRouter } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { EMPTY, of } from 'rxjs';
import { AuthStub, PERSON_USER } from '../../core/services/auth.fixtures';
import { AuthService } from '../../core/services/auth.service';
import { ProjectService } from '../../core/services/project.service';
import { ViewportService } from '../../core/services/viewport.service';
import { ProjectListComponent } from './project-list.component';

describe('ProjectListComponent, a new project from the menu (#856)', () => {
  const phone = signal(false);
  let dialog: jasmine.SpyObj<MatDialog>;

  beforeEach(() => {
    dialog = jasmine.createSpyObj('MatDialog', ['open']);
    dialog.open.and.returnValue({ afterClosed: () => EMPTY } as Partial<MatDialogRef<unknown>> as MatDialogRef<unknown>);
    TestBed.configureTestingModule({
      providers: [
        provideRouter([{ path: 'projects', component: ProjectListComponent }]),
        { provide: AuthService, useValue: new AuthStub(PERSON_USER) },
        { provide: ProjectService, useValue: { pollList: () => of([]) } },
        { provide: ViewportService, useValue: { phone, wide: signal(false) } },
      ],
    }).overrideComponent(ProjectListComponent, { add: { providers: [{ provide: MatDialog, useValue: dialog }] } });
  });

  it('opens the dialog once per use of the menu entry and takes the parameter out of the address', async () => {
    const harness = await RouterTestingHarness.create('/projects?new=1');
    await harness.fixture.whenStable();
    expect(dialog.open).toHaveBeenCalledTimes(1);
    expect(TestBed.inject(Location).path()).toBe('/projects');

    await TestBed.inject(Router).navigateByUrl('/projects?new=1');
    await harness.fixture.whenStable();
    expect(dialog.open).toHaveBeenCalledTimes(2);
    expect(TestBed.inject(Location).path()).toBe('/projects');
  });

  [true, false].forEach(onPhone => {
    it(`${onPhone ? 'has no button on a phone' : 'has the button on a wider window'} and opens nothing by itself`, async () => {
      phone.set(onPhone);
      const harness = await RouterTestingHarness.create('/projects');
      expect(harness.routeNativeElement?.querySelector('button.new-project') === null).toBe(onPhone);
      expect(dialog.open).not.toHaveBeenCalled();
    });
  });
});
