// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { FormControl, FormGroup } from '@angular/forms';
import { ResolutionInputComponent } from './resolution-input.component';
import { PERCENTAGE_VALIDATORS, RESOLUTION_VALIDATORS } from './job-create-form.validators';

/** Blender scenes SC-FM-2: the Scale % field, the scene's own size and the tiled final size. */

function parentForm(x: number | null, y: number | null, percentage: number): FormGroup {
  return new FormGroup({
    resolutionMode: new FormControl<'preset' | 'custom' | null>('preset'),
    resolutionPreset: new FormControl<string | null>('fhd1080'),
    resolutionX: new FormControl<number | null>(x, RESOLUTION_VALIDATORS),
    resolutionY: new FormControl<number | null>(y, RESOLUTION_VALIDATORS),
    resolutionPercentage: new FormControl<number | null>(percentage, PERCENTAGE_VALIDATORS),
  });
}

function text(fixture: ComponentFixture<unknown>, selector: string): string | null {
  const el: HTMLElement | null = fixture.nativeElement.querySelector(selector);
  return el ? (el.textContent ?? '').replace(/\s+/g, ' ').trim() : null;
}

describe('ResolutionInputComponent scene values (SC-FM-2)', () => {
  async function setup(form: FormGroup, inputs: { startCustom?: boolean; showFinalSize?: boolean }) {
    await TestBed.configureTestingModule({ imports: [ResolutionInputComponent, NoopAnimationsModule] }).compileComponents();
    const fixture = TestBed.createComponent(ResolutionInputComponent);
    Object.assign(fixture.componentInstance, { parentForm: form, ...inputs });
    fixture.detectChanges();
    return fixture;
  }

  it("starts in custom mode with the scene's size even when it matches a preset, and shows Scale %", async () => {
    const form = parentForm(1920, 1080, 50);
    const fixture = await setup(form, { startCustom: true });
    expect(form.value.resolutionMode).toBe('custom');
    expect(form.controls['resolutionX'].enabled).toBeTrue();
    expect(fixture.nativeElement.textContent).toContain('Scale %');
  });

  it('shows the final size floor(x × % / 100) × floor(y × % / 100) and follows the percentage', async () => {
    const form = parentForm(1281, 721, 50);
    const fixture = await setup(form, { startCustom: true, showFinalSize: true });
    expect(text(fixture, '.final-size')).toBe('Final size: 640×360 px');
    form.controls['resolutionPercentage'].setValue(100);
    fixture.detectChanges();
    expect(text(fixture, '.final-size')).toBe('Final size: 1281×721 px');
    form.controls['resolutionX'].setValue(null);
    fixture.detectChanges();
    expect(text(fixture, '.final-size')).toBeNull();
  });

  it('shows the number error texts of X and Scale % (SC-FM-2, SC-RD-6 ranges)', async () => {
    const form = parentForm(1280.5, 720, 40000);
    const fixture = await setup(form, { startCustom: true });
    form.markAllAsTouched();
    fixture.detectChanges();
    const errors = Array.from<HTMLElement>(fixture.nativeElement.querySelectorAll('mat-error')).map(e => e.textContent?.trim());
    expect(errors).toEqual(['Whole numbers only', 'At most 32767']);
  });
});
