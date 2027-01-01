// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MAT_DIALOG_DATA, MatDialogRef } from '@angular/material/dialog';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { of } from 'rxjs';
import { AnimationService } from '../../core/services/animation.service';
import { AuthService } from '../../core/services/auth.service';
import { AuthStub } from '../../core/services/auth.fixtures';
import { Job, JobService } from '../../core/services/job.service';
import { s45SceneInfo } from '../../core/services/scene-info.fixtures';
import { SceneInfo } from '../../core/services/scene-info.types';
import { TiledJobService } from '../../core/services/tiled-job.service';
import { JobPrefillData } from '../projects/job-create-form.types';
import { RenderFormHarness } from './render-form.harness.spec';

describe('Size and samples as choices (#871)', () => {
  let fixture: ComponentFixture<RenderFormHarness>;
  let form: RenderFormHarness;
  let jobs: jasmine.SpyObj<JobService>;

  async function setup(sceneInfo: SceneInfo | null, prefill?: Partial<JobPrefillData>): Promise<void> {
    jobs = jasmine.createSpyObj<JobService>('JobService', ['create']);
    jobs.create.and.returnValue(of({ name: 'Shot 010' } as Job));
    await TestBed.configureTestingModule({
      imports: [RenderFormHarness, NoopAnimationsModule],
      providers: [
        provideHttpClient(), provideHttpClientTesting(),
        { provide: AuthService, useValue: new AuthStub() },
        { provide: JobService, useValue: jobs },
        { provide: TiledJobService, useValue: {} }, { provide: AnimationService, useValue: {} },
        { provide: MatDialogRef, useValue: { close: () => undefined } },
        { provide: MAT_DIALOG_DATA, useValue: {
          projectId: 'p', assetId: 4, sceneInfo, blenderSeries: '4.5',
          prefill: prefill && { renderType: 'single', ...prefill },
        } },
      ],
    }).compileComponents();
    fixture = TestBed.createComponent(RenderFormHarness);
    form = fixture.componentInstance;
    fixture.detectChanges();
    TestBed.inject(HttpTestingController).match('/api/ffmpeg-status/').forEach(request => request.flush({ video_assembly_ready: true }));
    form.form.patchValue({ name: 'Shot 010', frame: 1 });
    fixture.detectChanges();
    await fixture.whenStable(); // the closed select shows its value after its options exist
    fixture.detectChanges();
  }

  const find = (selector: string) => fixture.nativeElement.querySelector(selector) as HTMLElement | null;
  const words = (selector: string) => (find(selector)?.textContent ?? '').replace(/\s+/g, ' ').trim();

  async function pickSize(option: string): Promise<void> {
    find('.size-choice .mat-mdc-select-trigger')!.click();
    fixture.detectChanges();
    Array.from(document.querySelectorAll<HTMLElement>('mat-option'))
      .find(o => o.textContent!.trim().startsWith(option))!.click();
    fixture.detectChanges();
    await fixture.whenStable();
  }

  function pickSamples(index: number): void {
    fixture.nativeElement.querySelectorAll('.samples-choice input')[index].click();
    fixture.detectChanges();
  }

  function type(control: string, value: string): void {
    const input = find(`input[formControlName=${control}]`) as HTMLInputElement;
    input.value = value;
    input.dispatchEvent(new Event('input'));
    fixture.detectChanges();
  }

  function sent(): Record<string, unknown> {
    form.onSubmit();
    const settings = { ...jobs.create.calls.mostRecent().args[0].render_settings } as Record<string, unknown>;
    delete settings['render.image_settings.file_format'];
    return settings;
  }

  it('opens as in the scene, shows no size or samples field and sends neither', async () => {
    await setup(s45SceneInfo());
    expect(words('.size-choice .mat-mdc-select-value')).toBe('As in the scene (640 x 360)');
    expect(words('.final-size')).toBe('Final size: 640 x 360 pixels.');
    expect(words('.samples-choice')).toContain('As in the scene (37)');
    expect(find('input[formControlName=resolutionX]')).toBeNull();
    expect(find('input[formControlName=samples]')).toBeNull();
    expect(sent()).toEqual({});
  });

  it('a preset is that size, and back to the scene sends nothing again', async () => {
    await setup(s45SceneInfo());
    await pickSize('4K UHD');
    expect(words('.final-size')).toBe('Final size: 3840 x 2160 pixels.');
    expect(sent()).toEqual({ 'render.resolution_x': 3840, 'render.resolution_y': 2160, 'render.resolution_percentage': 100 });
    await pickSize('As in the scene');
    expect(sent()).toEqual({});
  });

  it('"Other size" opens width, height and scale with the numbers there, and sends what is typed', async () => {
    await setup(s45SceneInfo());
    await pickSize('Other size');
    expect((find('input[formControlName=resolutionX]') as HTMLInputElement).value).toBe('1280');
    expect((find('input[formControlName=resolutionPercentage]') as HTMLInputElement).disabled).toBeFalse();
    type('resolutionX', '1600');
    type('resolutionY', '900');
    expect(words('.final-size')).toBe('Final size: 800 x 450 pixels.');
    expect(sent()).toEqual({ 'render.resolution_x': 1600, 'render.resolution_y': 900 });
  });

  it('other samples are sent; the scene\'s own again are not', async () => {
    await setup(s45SceneInfo());
    pickSamples(1);
    type('samples', '64');
    expect(sent()).toEqual({ 'cycles.samples': 64 });
    pickSamples(0);
    expect(sent()).toEqual({});
  });

  it('without scene values there is no "as in the scene" and every value is sent', async () => {
    await setup(null);
    expect(words('.size-choice .mat-mdc-select-value')).toBe('1080p (1920 x 1080)');
    expect(find('.samples-choice')).toBeNull();
    expect(sent()).toEqual({
      'cycles.samples': 128, 'render.resolution_x': 1920, 'render.resolution_y': 1080, 'render.resolution_percentage': 100,
    });
  });

  it('an earlier render\'s own size and samples show as what they are', async () => {
    await setup(s45SceneInfo(), { resolutionX: 3840, resolutionY: 2160, resolutionPercentage: 100, samples: 200 });
    expect(words('.size-choice .mat-mdc-select-value')).toBe('4K UHD (3840 x 2160)');
    expect((find('input[formControlName=samples]') as HTMLInputElement).value).toBe('200');
  });

  it('a number with a mistake is shown, not hidden behind a choice', async () => {
    await setup(s45SceneInfo({ resolution_percentage: 0 }));
    expect(find('input[formControlName=resolutionPercentage]')).not.toBeNull();
  });
});
