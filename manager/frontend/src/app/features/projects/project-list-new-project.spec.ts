// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Location } from '@angular/common';
import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { provideRouter } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { of } from 'rxjs';
import { ProjectService } from '../../core/services/project.service';
import { ViewportService } from '../../core/services/viewport.service';
import { ProjectListComponent } from './project-list.component';

@Component({ template: '' })
class BlankComponent {}

describe('ProjectListComponent: New project', () => {
  const phone = signal(false);
  let harness: RouterTestingHarness;

  beforeEach(() => {
    phone.set(false);
    TestBed.configureTestingModule({
      imports: [NoopAnimationsModule],
      providers: [
        provideRouter([
          { path: 'projects', component: ProjectListComponent }, { path: 'projects/new', component: BlankComponent },
        ]),
        { provide: ProjectService, useValue: { pollList: () => of([]) } },
        { provide: ViewportService, useValue: { phone, wide: signal(true) } },
      ],
    });
  });

  async function open(url: string): Promise<HTMLElement> {
    harness = await RouterTestingHarness.create(url);
    return harness.routeNativeElement!;
  }

  it('#871: an old ?new=1 link leads to the page of a new project', async () => {
    await open('/projects?new=1&state=done');
    await harness.fixture.whenStable();
    expect(TestBed.inject(Location).path()).toBe('/projects/new');
  });

  for (const onPhone of [true, false]) {
    it(`#856: ${onPhone ? 'has no button on a phone' : 'has the button on a wider window'}`, async () => {
      phone.set(onPhone);
      const page = await open('/projects?state=done');
      expect(page.querySelector('.new-project') === null).toBe(onPhone);
    });
  }

  it('#871: the button is a link to the page of a new project', async () => {
    const page = await open('/projects?state=done');
    expect(page.querySelector('.new-project')!.getAttribute('href')).toBe('/projects/new');
  });
});
