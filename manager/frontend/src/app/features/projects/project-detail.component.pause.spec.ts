// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { ActivatedRoute, Router, convertToParamMap } from '@angular/router';
import { of } from 'rxjs';
import { ProjectDetailComponent } from './project-detail.component';
import { ProjectPauseButtonComponent } from './project-pause-button.component';
import { ProjectService, ProjectDetail } from '../../core/services/project.service';
import { AssetService } from '../../core/services/asset.service';
import { JobService } from '../../core/services/job.service';
import { TiledJobService } from '../../core/services/tiled-job.service';
import { AnimationService } from '../../core/services/animation.service';

describe('ProjectDetailComponent project pause (PP-6)', () => {
  const paused = {
    id: 'p1', name: 'Paused Project', renderer: 'BLENDER', blender_version: 1, blender_version_details: null,
    engine_build: 'x', created_at: '2025-06-01T00:00:00Z', is_paused: true, unreal_measurement: null,
  } as ProjectDetail;

  function setup() {
    const projects = jasmine.createSpyObj('ProjectService', ['get']);
    projects.get.and.returnValue(of(paused));
    const assets = jasmine.createSpyObj('AssetService', ['list']);
    assets.list.and.returnValue(of([]));
    const jobs = jasmine.createSpyObj('JobService', ['pollList']);
    jobs.pollList.and.returnValue(of([]));
    const tiled = jasmine.createSpyObj('TiledJobService', ['list']);
    tiled.list.and.returnValue(of([]));
    const animations = jasmine.createSpyObj('AnimationService', ['list']);
    animations.list.and.returnValue(of([]));
    TestBed.configureTestingModule({
      imports: [ProjectDetailComponent, NoopAnimationsModule],
      providers: [
        { provide: ProjectService, useValue: projects },
        { provide: AssetService, useValue: assets },
        { provide: Router, useValue: jasmine.createSpyObj('Router', ['navigate']) },
        { provide: ActivatedRoute, useValue: { paramMap: of(convertToParamMap({ id: 'p1' })) } },
        { provide: JobService, useValue: jobs },
        { provide: TiledJobService, useValue: tiled },
        { provide: AnimationService, useValue: animations },
      ],
    });
    const fixture = TestBed.createComponent(ProjectDetailComponent);
    fixture.detectChanges();
    return { fixture, projects };
  }

  it('PP-6: a paused project shows the Paused chip and a Resume button', () => {
    const { fixture } = setup();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('mat-chip')?.textContent).toContain('Paused');
    expect(el.querySelector('.pause-toggle')?.textContent).toContain('Resume');
  });

  it('PP-6: when the button asks for a reload the page fetches the project again', () => {
    const { fixture, projects } = setup();
    projects.get.calls.reset();
    fixture.debugElement.query(sel => sel.componentInstance instanceof ProjectPauseButtonComponent)
      .componentInstance.reload.emit();
    expect(projects.get).toHaveBeenCalledWith('p1');
  });
});
