// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { MatDialogRef, MAT_DIALOG_DATA } from '@angular/material/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { of } from 'rxjs';
import { JobCreateFormComponent } from './job-create-form.component';
import { JobCreateDialogData } from './job-create-form.types';
import { NEGATIVE_FRAME_ERROR, NO_SCENE_NOTICE, SCENE_DEFAULT_HINT } from './scene-prefill.util';
import { Job, JobService } from '../../core/services/job.service';
import { TiledJobService } from '../../core/services/tiled-job.service';
import { AnimationService } from '../../core/services/animation.service';
import { CyclesFeatureSet, SceneInfo } from '../../core/services/scene-info.types';
import { s45SceneInfo } from '../../core/services/scene-info.fixtures';
import { AuthService } from '../../core/services/auth.service';
import { AuthStub } from '../../core/services/auth.fixtures';

/**
 * Blender scenes SC-FM-2..5: how the create form shows the scene's values.
 * The prefill and diff rules themselves are unit-tested in scene-prefill.util.spec.ts.
 */
describe('JobCreateFormComponent with scene values', () => {
  let fixture: ComponentFixture<JobCreateFormComponent>;
  let component: JobCreateFormComponent;
  let jobService: jasmine.SpyObj<JobService>;

  async function setup(sceneInfo: SceneInfo | null, blenderSeries = '4.5'): Promise<void> {
    jobService = jasmine.createSpyObj<JobService>('JobService', ['create']);
    const data: JobCreateDialogData = { projectId: 'proj-uuid', assetId: 42, sceneInfo, blenderSeries };
    await TestBed.configureTestingModule({
      imports: [JobCreateFormComponent, NoopAnimationsModule],
      providers: [
        { provide: AuthService, useValue: new AuthStub() },
        provideHttpClient(), provideHttpClientTesting(),
        { provide: JobService, useValue: jobService },
        { provide: TiledJobService, useValue: jasmine.createSpyObj('TiledJobService', ['create']) },
        { provide: AnimationService, useValue: jasmine.createSpyObj('AnimationService', ['create']) },
        { provide: MatDialogRef, useValue: jasmine.createSpyObj('MatDialogRef', ['close']) },
        { provide: MAT_DIALOG_DATA, useValue: data },
      ],
    }).compileComponents();
    fixture = TestBed.createComponent(JobCreateFormComponent);
    component = fixture.componentInstance;
    fixture.detectChanges();
    TestBed.inject(HttpTestingController).match('/api/ffmpeg-status/')
      .forEach(r => r.flush({ video_assembly_ready: true }));
    fixture.detectChanges();
  }

  function page(): string {
    return (fixture.nativeElement.textContent ?? '').replace(/\s+/g, ' ');
  }

  function rerender(change: () => void): void {
    change();
    fixture.detectChanges();
  }

  it('opens with the s45 values, the scene size in custom mode and its NTSC frame rate', async () => {
    await setup(s45SceneInfo());
    expect(component.form.getRawValue()).toEqual(jasmine.objectContaining({
      renderEngine: 'CYCLES', samples: 37, featureSet: 'EXPERIMENTAL', resolutionMode: 'custom',
      resolutionX: 1280, resolutionY: 720, resolutionPercentage: 50,
      startFrame: 0, endFrame: 48, frameStep: 2, videoFramerate: [30000, 1001],
    }));
    expect(page()).not.toContain(NO_SCENE_NOTICE);
  });

  it('shows the notice when there are no scene values (SC-FM-4)', async () => {
    await setup(null);
    expect(page()).toContain(NO_SCENE_NOTICE);
  });

  it('shows the negative-frame error at once and allows frame 0 (SC-FM-5)', async () => {
    await setup(s45SceneInfo());
    expect(component.form.controls.frame.value).toBe(-3);
    expect(page()).toContain(NEGATIVE_FRAME_ERROR);
    rerender(() => component.form.controls.frame.setValue(0));
    expect(component.form.controls.frame.valid).toBeTrue();
    expect(page()).not.toContain(NEGATIVE_FRAME_ERROR);
  });

  const featureSetCases: [string, SceneInfo, string, boolean][] = [
    ['Cycles on 4.5', s45SceneInfo(), '4.5', true],
    ['Cycles on 5.0', s45SceneInfo(), '5.0', false],
    ['Eevee on 4.5', s45SceneInfo({ engine_choice: 'BLENDER_EEVEE_NEXT' }), '4.5', false],
  ];
  for (const [label, info, series, shown] of featureSetCases) {
    it(`${shown ? 'shows' : 'hides'} the Cycles feature set for ${label}`, async () => {
      await setup(info, series);
      expect(page().includes('Cycles Feature Set')).toBe(shown);
    });
  }

  it('hides samples for Workbench and refills the scene samples on an engine change', async () => {
    await setup(s45SceneInfo());
    rerender(() => {
      component.form.controls.renderEngine.setValue('WORKBENCH');
      component.onEngineChange();
    });
    expect(component.form.controls.samples.disabled).toBeTrue();
    expect(page()).not.toContain('Samples');
    rerender(() => {
      component.form.controls.renderEngine.setValue('BLENDER_EEVEE_NEXT');
      component.onEngineChange();
    });
    expect(component.form.controls.samples.enabled).toBeTrue();
    expect(component.form.controls.samples.value).toBe(64);
  });

  it('leaves unread samples empty with the "Scene default" hint, not required', async () => {
    await setup(s45SceneInfo({ cycles_samples: null }));
    expect(component.form.controls.samples.value).toBeNull();
    expect(component.form.controls.samples.valid).toBeTrue();
    expect(page()).toContain(SCENE_DEFAULT_HINT);
  });

  it('selects no engine for an unknown scene engine and shows the warning', async () => {
    await setup(s45SceneInfo({ engine: 'OCTANE', engine_choice: null }));
    expect(component.form.controls.renderEngine.value).toBeNull();
    expect(page()).toContain("render engine 'OCTANE'");
  });

  it('shows the final size for tiled jobs and tiled animations only', async () => {
    await setup(s45SceneInfo());
    const finalSize = (): string | undefined => fixture.nativeElement.querySelector('.final-size')?.textContent;
    expect(finalSize()).toBeUndefined();
    rerender(() => (component.renderType = 'tiled'));
    expect(finalSize()).toContain('640×360');
    rerender(() => (component.renderType = 'animation'));
    expect(finalSize()).toBeUndefined();
    rerender(() => component.form.controls.animTilingConfig.setValue('2x2'));
    expect(finalSize()).toContain('640×360');
  });

  it('shows the frame-rate note for an unlisted scene rate while a video is on', async () => {
    await setup(s45SceneInfo({ fps: 12, fps_base: 1 }));
    rerender(() => (component.renderType = 'animation'));
    expect(page()).not.toContain("The scene's frame rate is 12 fps");
    rerender(() => component.form.controls.generateVideo.setValue(true));
    expect(page()).toContain("The scene's frame rate is 12 fps");
  });

  const submitCases: [string, CyclesFeatureSet, CyclesFeatureSet][] = [
    ['an unchanged feature set as SCENE', 'EXPERIMENTAL', 'SCENE'],
    ['a changed feature set as itself', 'SUPPORTED', 'SUPPORTED'],
  ];
  for (const [label, featureSet, sent] of submitCases) {
    it(`submits against the scene and sends ${label} (SC-FM-3)`, async () => {
      await setup(s45SceneInfo());
      jobService.create.and.returnValue(of({ name: 'Shot 010' } as Job));
      component.form.patchValue({ name: 'Shot 010', frame: 0, featureSet });
      component.onSubmit();
      const payload = jobService.create.calls.mostRecent().args[0];
      expect(payload.cycles_feature_set).toBe(sent);
      expect(payload.render_settings).toEqual({ 'render.image_settings.file_format': 'PNG' });
    });
  }
});
