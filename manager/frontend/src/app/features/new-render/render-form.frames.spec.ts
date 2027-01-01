// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { MatDialogRef, MAT_DIALOG_DATA } from '@angular/material/dialog';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { of } from 'rxjs';
import { RenderFormHarness } from './render-form.harness.spec';
import { JobCreateDialogData, RenderType } from '../projects/job-create-form.types';
import { Job, JobService } from '../../core/services/job.service';
import { TiledJob, TiledJobService } from '../../core/services/tiled-job.service';
import { Animation, AnimationService } from '../../core/services/animation.service';
import { SceneInfo } from '../../core/services/scene-info.types';
import { s45SceneInfo } from '../../core/services/scene-info.fixtures';
import { AuthService } from '../../core/services/auth.service';
import { AuthStub } from '../../core/services/auth.fixtures';
import { FRAME_TOO_HIGH_ERROR } from '../projects/scene-prefill.util';

/**
 * Blender scenes SC-FM-5: only the frame fields the render type shows are
 * validated, so s45's current frame -3 blocks a single job but not a tiled
 * job or an animation. SC-FM-2 with the SC-RD-6 ranges: the samples
 * validators follow the engine. The validator rules themselves are in
 * job-create-form.validators.spec.ts.
 */
describe('Render form frame fields and samples validators', () => {
  let fixture: ComponentFixture<RenderFormHarness>;
  let component: RenderFormHarness;
  let jobs: jasmine.SpyObj<JobService>;
  let tiled: jasmine.SpyObj<TiledJobService>;
  let animations: jasmine.SpyObj<AnimationService>;

  async function setup(sceneInfo: SceneInfo | null): Promise<void> {
    jobs = jasmine.createSpyObj<JobService>('JobService', ['create']);
    jobs.create.and.returnValue(of({ name: 'Shot 010' } as Job));
    tiled = jasmine.createSpyObj<TiledJobService>('TiledJobService', ['create']);
    tiled.create.and.returnValue(of({ name: 'Shot 010' } as TiledJob));
    animations = jasmine.createSpyObj<AnimationService>('AnimationService', ['create']);
    animations.create.and.returnValue(of({ name: 'Shot 010' } as Animation));
    const data: JobCreateDialogData = { projectId: 'proj-uuid', assetId: 42, sceneInfo, blenderSeries: '4.5' };
    await TestBed.configureTestingModule({
      imports: [RenderFormHarness, NoopAnimationsModule],
      providers: [
        { provide: AuthService, useValue: new AuthStub() },
        provideHttpClient(), provideHttpClientTesting(),
        { provide: JobService, useValue: jobs },
        { provide: TiledJobService, useValue: tiled },
        { provide: AnimationService, useValue: animations },
        { provide: MatDialogRef, useValue: jasmine.createSpyObj('MatDialogRef', ['close']) },
        { provide: MAT_DIALOG_DATA, useValue: data },
      ],
    }).compileComponents();
    fixture = TestBed.createComponent(RenderFormHarness);
    component = fixture.componentInstance;
    component.form.controls.name.setValue('Shot 010');
    fixture.detectChanges();
  }

  function switchTo(type: RenderType): void {
    component.renderType = type;
    component.onRenderTypeChange();
    fixture.detectChanges();
  }

  it('blocks a single job on a negative frame', async () => {
    await setup(s45SceneInfo());
    component.form.controls.frame.setValue(-3);
    expect(component.form.invalid).toBeTrue();
    component.onSubmit();
    expect(jobs.create).not.toHaveBeenCalled();
  });

  it('submits a tiled job from s45, whose frame fields are hidden', async () => {
    await setup(s45SceneInfo());
    switchTo('tiled');
    expect(component.form.valid).toBeTrue();
    component.onSubmit();
    expect(tiled.create).toHaveBeenCalledTimes(1);
  });

  it("submits an animation from s45 with the scene's frames 0 to 48 step 2", async () => {
    await setup(s45SceneInfo());
    switchTo('animation');
    expect(component.form.valid).toBeTrue();
    component.onSubmit();
    expect(animations.create.calls.mostRecent().args[0]).toEqual(jasmine.objectContaining({
      start_frame: 0, end_frame: 48, frame_step: 2,
    }));
  });

  it('lets a negative frame start block only the animation', async () => {
    await setup(s45SceneInfo({ frame_start: -5, frame_current: 1 }));
    expect(component.form.valid).withContext('single').toBeTrue();
    switchTo('tiled');
    expect(component.form.valid).withContext('tiled').toBeTrue();
    switchTo('animation');
    expect(component.form.controls.startFrame.hasError('min')).toBeTrue();
  });

  for (const [type, field] of [['single', 'frame'], ['animation', 'startFrame'], ['animation', 'endFrame']] as const) {
    it(`takes ${field} up to Blender's last frame and no higher (#645)`, async () => {
      await setup(s45SceneInfo({ frame_current: 1 }));
      switchTo(type);
      const control = component.form.controls[field];
      control.setValue(1_048_574);
      expect(control.valid).toBeTrue();
      control.setValue(1_048_575);
      control.markAsTouched();
      fixture.detectChanges();
      expect(control.hasError('max')).toBeTrue();
      expect(fixture.nativeElement.textContent).toContain(FRAME_TOO_HIGH_ERROR);
    });
  }

  it('shows a prefilled end frame above the limit at once (#645)', async () => {
    await setup(s45SceneInfo({ frame_end: 1_048_575 }));
    switchTo('animation');
    expect(fixture.nativeElement.textContent).toContain(FRAME_TOO_HIGH_ERROR);
  });

  const RANGE_ERROR = 'The last frame must not be before the first';

  /** Types into the rendered field and leaves it, as a person does. */
  function type(field: 'startFrame' | 'endFrame', value: number): void {
    const input: HTMLInputElement = fixture.nativeElement.querySelector(`input[formControlName="${field}"]`);
    input.value = String(value);
    input.dispatchEvent(new Event('input'));
    input.dispatchEvent(new Event('blur'));
    fixture.detectChanges();
  }

  const page = (): string => fixture.nativeElement.textContent;

  it('shows the range message for a raised start and a lowered end, and removes it (#649)', async () => {
    await setup(s45SceneInfo());
    switchTo('animation');
    component.form.controls.startFrame.setValue(60);
    fixture.detectChanges();
    expect(page()).withContext('untouched').not.toContain(RANGE_ERROR);
    type('startFrame', 60);
    expect(page()).withContext('start raised').toContain(RANGE_ERROR);
    type('startFrame', 10);
    expect(page()).withContext('start put right').not.toContain(RANGE_ERROR);
    type('endFrame', 5);
    expect(page()).withContext('end lowered').toContain(RANGE_ERROR);
    type('endFrame', 48);
    expect(page()).withContext('end put right').not.toContain(RANGE_ERROR);
    const end: HTMLInputElement = fixture.nativeElement.querySelector('input[formControlName="endFrame"]');
    expect(end.getAttribute('aria-invalid')).withContext('end no longer marked wrong').toBe('false');
  });

  it('shows a prefilled wrong range at once (#649)', async () => {
    await setup(s45SceneInfo({ frame_start: 10, frame_end: 5 }));
    switchTo('animation');
    expect(page()).toContain(RANGE_ERROR);
  });

  it('adds no range message to a start frame above the limit (#649)', async () => {
    await setup(s45SceneInfo());
    switchTo('animation');
    type('startFrame', 1_048_575);
    expect(page()).toContain(FRAME_TOO_HIGH_ERROR);
    expect(page()).not.toContain(RANGE_ERROR);
  });

  it('makes samples required without scene values and moves the range with the engine', async () => {
    await setup(null);
    const samples = component.form.controls.samples;
    samples.setValue(null);
    expect(samples.hasError('required')).toBeTrue();
    samples.setValue(20_000_000);
    expect(samples.hasError('max')).withContext('Cycles').toBeTrue();
    component.form.controls.renderEngine.setValue('BLENDER_EEVEE_NEXT');
    component.onEngineChange();
    expect(samples.valid).withContext('Eevee').toBeTrue();
    component.form.controls.renderEngine.setValue('WORKBENCH');
    component.onEngineChange();
    expect(samples.disabled).withContext('Workbench').toBeTrue();
  });

  it('shows the samples error text', async () => {
    await setup(s45SceneInfo());
    component.form.controls.samples.setValue(12.5);
    component.form.controls.samples.markAsTouched();
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Whole numbers only');
  });
});
