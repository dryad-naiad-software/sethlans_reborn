// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Location } from '@angular/common';
import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { MatDialog } from '@angular/material/dialog';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { Router, provideRouter } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { EMPTY, of } from 'rxjs';
import { ProjectService } from '../../core/services/project.service';
import { ViewportService } from '../../core/services/viewport.service';
import { ProjectListComponent } from './project-list.component';

describe('ProjectListComponent: New project', () => {
  const phone = signal(false);
  let dialog: jasmine.Spy;
  let harness: RouterTestingHarness;

  beforeEach(() => {
    phone.set(false);
    dialog = jasmine.createSpy('open').and.returnValue({ afterClosed: () => EMPTY });
    TestBed.configureTestingModule({
      imports: [NoopAnimationsModule],
      providers: [
        provideRouter([{ path: 'projects', component: ProjectListComponent }]),
        { provide: ProjectService, useValue: { pollList: () => of([]) } },
        { provide: ViewportService, useValue: { phone, wide: signal(true) } },
        { provide: MatDialog, useValue: { open: dialog } },
      ],
    });
  });

  async function open(url: string): Promise<HTMLElement> {
    harness = await RouterTestingHarness.create(url);
    return harness.routeNativeElement!;
  }

  it('#856: the menu entry opens the dialog once per use and its parameter goes, the others stay', async () => {
    await open('/projects?new=1&state=done');
    await harness.fixture.whenStable();
    expect(dialog).toHaveBeenCalledTimes(1);
    expect(TestBed.inject(Location).path()).toBe('/projects?state=done');
    await TestBed.inject(Router).navigateByUrl('/projects?new=1');
    await harness.fixture.whenStable();
    expect(dialog).toHaveBeenCalledTimes(2);
  });

  for (const onPhone of [true, false]) {
    it(`#856: ${onPhone ? 'has no button on a phone' : 'has the button on a wider window'}`, async () => {
      phone.set(onPhone);
      const page = await open('/projects?state=done');
      expect(page.querySelector('.new-project') === null).toBe(onPhone);
      expect(dialog).not.toHaveBeenCalled();
    });
  }

  it('goes to the project the dialog made', async () => {
    dialog.and.returnValue({ afterClosed: () => of({ id: 'made' }) });
    const page = await open('/projects?state=done');
    const navigate = spyOn(TestBed.inject(Router), 'navigate');
    page.querySelector<HTMLElement>('.new-project')!.click();
    expect(navigate).toHaveBeenCalledOnceWith(['/projects', 'made']);
  });

  it('#863: a cancelled dialog goes nowhere', async () => {
    dialog.and.returnValue({ afterClosed: () => of(undefined) });
    const page = await open('/projects?state=done');
    const navigate = spyOn(TestBed.inject(Router), 'navigate');
    page.querySelector<HTMLElement>('.new-project')!.click();
    expect(dialog).toHaveBeenCalledTimes(1);
    expect(navigate).not.toHaveBeenCalled();
  });
});
