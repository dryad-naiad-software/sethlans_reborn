// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { MatSnackBar } from '@angular/material/snack-bar';
import { MatDialogRef, MAT_DIALOG_DATA } from '@angular/material/dialog';
import { of } from 'rxjs';
import { JobCreateFormComponent } from './job-create-form.component';
import { JobService } from '../../core/services/job.service';
import { TiledJob, TiledJobService } from '../../core/services/tiled-job.service';
import { Animation, AnimationService } from '../../core/services/animation.service';
import { EEVEE_TILING_WARNING, COMPOSITOR_TILING_WARNING } from './tiling-warning.component';
import { AuthService } from '../../core/services/auth.service';
import { AuthStub } from '../../core/services/auth.fixtures';

/** VO-TILE-5 in the create form: the warning follows the grid and never blocks submit. */
describe('JobCreateFormComponent — tiling warning', () => {
  let fixture: ComponentFixture<JobCreateFormComponent>;
  let component: JobCreateFormComponent;
  let tiled: jasmine.SpyObj<TiledJobService>;
  let animation: jasmine.SpyObj<AnimationService>;

  beforeEach(async () => {
    tiled = jasmine.createSpyObj('TiledJobService', ['create']);
    animation = jasmine.createSpyObj('AnimationService', ['create']);
    await TestBed.configureTestingModule({
      imports: [JobCreateFormComponent, NoopAnimationsModule],
      providers: [
        { provide: AuthService, useValue: new AuthStub() },
        provideHttpClient(), provideHttpClientTesting(),
        { provide: JobService, useValue: jasmine.createSpyObj('JobService', ['create']) },
        { provide: TiledJobService, useValue: tiled },
        { provide: AnimationService, useValue: animation },
        { provide: MatDialogRef, useValue: jasmine.createSpyObj('MatDialogRef', ['close']) },
        { provide: MAT_DIALOG_DATA, useValue: { projectId: 'proj-uuid', assetId: 42 } },
      ],
    }).compileComponents();
    fixture = TestBed.createComponent(JobCreateFormComponent);
    component = fixture.componentInstance;
    spyOn(fixture.debugElement.injector.get(MatSnackBar), 'open');
    fixture.detectChanges();
  });

  function warningText(): string | null {
    const el = fixture.nativeElement.querySelector('.tiling-warning') as HTMLElement | null;
    return el ? el.textContent : null;
  }

  function submitButton(): HTMLButtonElement {
    return fixture.nativeElement.querySelector('mat-dialog-actions button[color="primary"]');
  }

  it('shows no warning for a single render', () => {
    component.renderType = 'single';
    component.form.patchValue({ renderEngine: 'BLENDER_EEVEE_NEXT' });
    fixture.detectChanges();
    expect(warningText()).toBeNull();
  });

  it('shows the Eevee and compositor lines for a tiled Eevee render and still submits', () => {
    component.renderType = 'tiled';
    component.form.patchValue({ name: 'Tiled Eevee', renderEngine: 'BLENDER_EEVEE_NEXT', tilingConfig: '3x3' });
    fixture.detectChanges();
    expect(warningText()).toContain(EEVEE_TILING_WARNING);
    expect(warningText()).toContain(COMPOSITOR_TILING_WARNING);
    expect(component.form.valid).toBeTrue();
    expect(submitButton().disabled).toBeFalse();

    tiled.create.and.returnValue(of({ name: 'Tiled Eevee' } as TiledJob));
    submitButton().click();
    expect(tiled.create).toHaveBeenCalledTimes(1);
  });

  it('follows the animation tiling choice: nothing with None, the lines with a grid', () => {
    component.renderType = 'animation';
    component.form.patchValue({ name: 'Anim Eevee', renderEngine: 'BLENDER_EEVEE_NEXT', animTilingConfig: 'NONE' });
    fixture.detectChanges();
    expect(warningText()).toBeNull();

    component.form.patchValue({ animTilingConfig: '2x2' });
    fixture.detectChanges();
    expect(warningText()).toContain(EEVEE_TILING_WARNING);
    expect(submitButton().disabled).toBeFalse();

    animation.create.and.returnValue(of({ name: 'Anim Eevee' } as Animation));
    submitButton().click();
    expect(animation.create).toHaveBeenCalledTimes(1);
  });
});
