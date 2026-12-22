// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { By } from '@angular/platform-browser';
import { ActivatedRoute, Router, convertToParamMap } from '@angular/router';
import { MatDialog } from '@angular/material/dialog';
import { BehaviorSubject, of } from 'rxjs';
import { ProjectDetailComponent } from './project-detail.component';
import { ProjectSceneSectionComponent } from './project-scene-section.component';
import { JobCreateFormComponent } from './job-create-form.component';
import { ProjectDetail, ProjectService } from '../../core/services/project.service';
import { Asset, AssetService } from '../../core/services/asset.service';
import { AuthService } from '../../core/services/auth.service';
import { AuthStub } from '../../core/services/auth.fixtures';
import { JobService } from '../../core/services/job.service';
import { TiledJobService } from '../../core/services/tiled-job.service';
import { AnimationService } from '../../core/services/animation.service';
import { blenderAssetFixture } from '../../core/services/asset.fixtures';
import { s45SceneInfo } from '../../core/services/scene-info.fixtures';

const PROJECT: ProjectDetail = {
  id: 'blender-uuid', name: 'Scenes', blender_version: 1, renderer: 'BLENDER', engine_build: '',
  blender_version_details: {
    id: 1, major: 4, minor: 5, series: '4.5', resolved_version: '4.5.3', is_default: true,
    added_at: '2025-01-01T00:00:00Z', last_patch_check: null,
  },
  created_at: '2025-06-01T00:00:00Z', unreal_measurement: null,
};

const scene = (overrides: Partial<Asset>): Asset => blenderAssetFixture(PROJECT, { id: 5, ...overrides });
const CHOOSE = scene({ scene_status: 'choose', blend_candidates: ['a.blend', 'b.blend'] });
const READY = scene({ scene_status: 'ready', blend_path: 'a.blend', scene_info: s45SceneInfo() });

/**
 * Blender scenes SC-FM-1/SC-FM-2 on the project page: the scene section, Create Job disabled while `choose`,
 * and the job form prefilled only from a `ready` scene.
 */
describe('ProjectDetailComponent scene section', () => {
  let fixture: ComponentFixture<ProjectDetailComponent>;
  let assetService: jasmine.SpyObj<AssetService>;
  let dialogOpen: jasmine.Spy;

  beforeEach(async () => {
    const projectService = jasmine.createSpyObj<ProjectService>('ProjectService', ['get', 'delete']);
    projectService.get.and.returnValue(of(PROJECT));
    assetService = jasmine.createSpyObj<AssetService>('AssetService', ['list', 'chooseBlend', 'readScene']);
    const jobs = jasmine.createSpyObj<JobService>('JobService', ['pollList', 'list']);
    jobs.pollList.and.returnValue(of([]));
    jobs.list.and.returnValue(of([]));
    const tiled = jasmine.createSpyObj<TiledJobService>('TiledJobService', ['list']);
    tiled.list.and.returnValue(of([]));
    const anims = jasmine.createSpyObj<AnimationService>('AnimationService', ['list']);
    anims.list.and.returnValue(of([]));
    await TestBed.configureTestingModule({
      imports: [ProjectDetailComponent, NoopAnimationsModule],
      providers: [
        { provide: ProjectService, useValue: projectService },
        { provide: AssetService, useValue: assetService },
        { provide: AuthService, useValue: new AuthStub() },
        { provide: Router, useValue: jasmine.createSpyObj<Router>('Router', ['navigate']) },
        { provide: ActivatedRoute, useValue: { paramMap: new BehaviorSubject(convertToParamMap({ id: PROJECT.id })) } },
        { provide: JobService, useValue: jobs },
        { provide: TiledJobService, useValue: tiled },
        { provide: AnimationService, useValue: anims },
      ],
    }).compileComponents();
  });

  function render(asset: Asset): void {
    assetService.list.and.returnValue(of([asset]));
    fixture = TestBed.createComponent(ProjectDetailComponent);
    fixture.detectChanges();
    dialogOpen = spyOn(fixture.debugElement.injector.get(MatDialog), 'open');
  }

  function section(): ProjectSceneSectionComponent | undefined {
    return fixture.debugElement.query(By.directive(ProjectSceneSectionComponent))?.componentInstance;
  }

  function createJobButton(): HTMLButtonElement | undefined {
    return Array.from<HTMLButtonElement>(fixture.nativeElement.querySelectorAll('button'))
      .find(b => (b.textContent ?? '').includes('Create Job'));
  }

  it('shows no scene section for an asset without a scene read', () => {
    render(scene({ scene_status: '' }));
    expect(section()).toBeUndefined();
  });

  it('disables Create Job while the scene is choose and enables it once the section answers ready', () => {
    render(CHOOSE);
    expect(createJobButton()?.disabled).toBeTrue();
    fixture.componentInstance.openCreateRender();
    expect(dialogOpen).not.toHaveBeenCalled();
    section()!.assetChange.emit(READY);
    fixture.detectChanges();
    expect(fixture.componentInstance.asset).toBe(READY);
    expect(fixture.componentInstance.assets).toEqual([READY]);
    expect(createJobButton()?.disabled).toBeFalse();
  });

  const formCases: [string, Asset, unknown][] = [
    ['ready scene', READY, READY.scene_info],
    // scene_info is set here only to show the status, not the field, gates the prefill.
    ['failed scene', scene({ scene_status: 'failed', scene_info: s45SceneInfo() }), null],
  ];
  for (const [label, asset, sceneInfo] of formCases) {
    it(`opens the job form ${sceneInfo ? 'with' : 'without'} scene values for a ${label}`, () => {
      render(asset);
      createJobButton()!.click();
      expect(dialogOpen).toHaveBeenCalledWith(JobCreateFormComponent, {
        width: '700px', data: { projectId: PROJECT.id, assetId: 5, sceneInfo, blenderSeries: '4.5' },
      });
    });
  }

  it('fetches the asset again when the section reports it stale', () => {
    render(CHOOSE);
    assetService.list.and.returnValue(of([READY]));
    section()!.stale.emit();
    expect(assetService.list).toHaveBeenCalledTimes(2);
    expect(fixture.componentInstance.asset).toBe(READY);
  });
});
