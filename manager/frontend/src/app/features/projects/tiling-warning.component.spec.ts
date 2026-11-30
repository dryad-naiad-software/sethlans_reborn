// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { Component } from '@angular/core';
import {
  TilingWarningComponent, EEVEE_TILING_WARNING, CYCLES_TILING_WARNING, WORKBENCH_TILING_WARNING,
  COMPOSITOR_TILING_WARNING,
} from './tiling-warning.component';

/** VO-TILE-5: seam warnings while a tile grid is chosen (OQ-3 (a): compositor line on every grid). */
@Component({
  standalone: true,
  imports: [TilingWarningComponent],
  template: `<app-tiling-warning [engine]="engine" [grid]="grid" [usesCompositor]="usesCompositor" />`,
})
class HostComponent {
  engine: string | null = 'CYCLES';
  grid: string | null = '4x4';
  usesCompositor: boolean | null = null;
}

describe('TilingWarningComponent', () => {
  let fixture: ComponentFixture<HostComponent>;

  function render(engine: string | null, grid: string | null, usesCompositor: boolean | null = null): string[] {
    Object.assign(fixture.componentInstance, { engine, grid, usesCompositor });
    fixture.detectChanges();
    const items = fixture.nativeElement.querySelectorAll('.tiling-warning li') as NodeListOf<HTMLElement>;
    return Array.from(items).map(li => li.textContent?.trim() ?? '');
  }

  beforeEach(async () => {
    await TestBed.configureTestingModule({ imports: [HostComponent] }).compileComponents();
    fixture = TestBed.createComponent(HostComponent);
  });

  it('shows the Eevee line and the compositor line for Eevee with a grid', () => {
    expect(render('BLENDER_EEVEE_NEXT', '3x3')).toEqual([EEVEE_TILING_WARNING, COMPOSITOR_TILING_WARNING]);
  });

  it('shows the Cycles line and the compositor line for Cycles with a grid', () => {
    expect(render('CYCLES', '2x2')).toEqual([CYCLES_TILING_WARNING, COMPOSITOR_TILING_WARNING]);
  });

  it('shows the Workbench line and the compositor line for Workbench with a grid', () => {
    expect(render('WORKBENCH', '5x5')).toEqual([WORKBENCH_TILING_WARNING, COMPOSITOR_TILING_WARNING]);
  });

  it('shows only the compositor line for an engine it does not know', () => {
    expect(render('SOME_FUTURE_ENGINE', '2x2')).toEqual([COMPOSITOR_TILING_WARNING]);
  });

  for (const grid of [null, '', 'NONE']) {
    it(`shows nothing without a grid (${JSON.stringify(grid)})`, () => {
      expect(render('BLENDER_EEVEE_NEXT', grid)).toEqual([]);
      expect(fixture.nativeElement.querySelector('.tiling-warning')).toBeNull();
    });
  }

  it('updates when the engine or grid changes', () => {
    expect(render('CYCLES', 'NONE')).toEqual([]);
    expect(render('BLENDER_EEVEE_NEXT', '4x4')).toContain(EEVEE_TILING_WARNING);
    expect(render('CYCLES', '4x4')).not.toContain(EEVEE_TILING_WARNING);
  });

  it('hides the compositor line only when the scene is known not to use the compositor', () => {
    expect(render('CYCLES', '4x4', true)).toContain(COMPOSITOR_TILING_WARNING);
    expect(render('CYCLES', '4x4', false)).toEqual([CYCLES_TILING_WARNING]);
  });
});
