// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { MatDialogRef, MAT_DIALOG_DATA } from '@angular/material/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { of } from 'rxjs';
import { RenderFormHarness } from './render-form.harness.spec';
import { JobService } from '../../core/services/job.service';
import { TiledJobService } from '../../core/services/tiled-job.service';
import { Animation, AnimationService } from '../../core/services/animation.service';

/**
 * VO-RATE-5: the video frame rate is a select of the original's list. Whole
 * rates are sent as an int, NTSC rates as their exact pair. Driven through the
 * real create form, so the form's own validators are covered too (a numeric
 * max validator would read [60000, 1001] as 60000 and block the submit).
 */
describe('Video frame rate select (VO-RATE-5)', () => {
  let fixture: ComponentFixture<RenderFormHarness>;
  let component: RenderFormHarness;
  let animationService: jasmine.SpyObj<AnimationService>;

  beforeEach(async () => {
    animationService = jasmine.createSpyObj('AnimationService', ['create']);
    animationService.create.and.returnValue(of({ name: 'Walk' } as Animation));
    await TestBed.configureTestingModule({
      imports: [RenderFormHarness, NoopAnimationsModule],
      providers: [
        provideHttpClient(), provideHttpClientTesting(),
        { provide: JobService, useValue: jasmine.createSpyObj('JobService', ['create']) },
        { provide: TiledJobService, useValue: jasmine.createSpyObj('TiledJobService', ['create']) },
        { provide: AnimationService, useValue: animationService },
        { provide: MatDialogRef, useValue: jasmine.createSpyObj('MatDialogRef', ['close']) },
        { provide: MAT_DIALOG_DATA, useValue: { projectId: 'p', assetId: 1 } },
      ],
    }).compileComponents();
    fixture = TestBed.createComponent(RenderFormHarness);
    component = fixture.componentInstance;
    component.renderType = 'animation';
    component.form.patchValue({ name: 'Walk', generateVideo: true });
    fixture.detectChanges();
    TestBed.inject(HttpTestingController).match('/api/ffmpeg-status/').forEach(request => request.flush({ video_assembly_ready: true }));
  });

  /** The preset select comes first in the row; the rate select is second. */
  function rateSelect(): HTMLElement {
    const selects = fixture.nativeElement.querySelectorAll('.video-controls > .form-row mat-select');
    expect(selects.length).withContext('preset and rate selects').toBe(2);
    return selects[1] as HTMLElement;
  }

  it('shows 24 by default', async () => {
    await fixture.whenStable(); // mat-select shows its first value after a microtask
    fixture.detectChanges();
    expect(rateSelect().textContent?.trim()).toBe('24');
  });

  it('shows a pair set from outside (a new array) as its text', () => {
    component.form.controls.videoFramerate.setValue([30000, 1001]);
    fixture.detectChanges();
    expect(rateSelect().textContent?.trim()).toBe('29.97');
  });

  it('choosing 29.97 in the opened select puts [30000, 1001] in the control', () => {
    rateSelect().click();
    fixture.detectChanges();
    const option = Array.from(document.querySelectorAll('mat-option'))
      .find(o => (o.textContent ?? '').trim() === '29.97') as HTMLElement | undefined;
    expect(option).withContext('29.97 option').toBeDefined();
    option!.click();
    fixture.detectChanges();
    expect(component.form.controls.videoFramerate.value).toEqual([30000, 1001]);
  });

  it('sends 59.94 as [60000, 1001] and an int rate as an int', () => {
    for (const rate of [[60000, 1001] as [number, number], 25]) {
      component.form.controls.videoFramerate.setValue(rate);
      expect(component.form.valid).withContext(`form valid at ${rate}`).toBeTrue();
      component.onSubmit();
      const sent = animationService.create.calls.mostRecent().args[0];
      expect(JSON.parse(JSON.stringify(sent.video_settings)).framerate).toEqual(rate);
    }
  });
});
