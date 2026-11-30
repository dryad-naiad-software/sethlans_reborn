// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, computed, input } from '@angular/core';
import { MatIconModule } from '@angular/material/icon';
import { components } from '../../core/api-types';

type RenderEngine = components['schemas']['RenderEngineEnum'];

export const EEVEE_TILING_WARNING =
  'Eevee renders each tile on its own, so effects that read nearby pixels can show seams: ' +
  'screen-space ray tracing and refraction, fast GI and ambient occlusion, subsurface scattering, ' +
  'volumes, depth of field and motion blur. Use Cycles, or no tiling, for final frames.';
export const CYCLES_TILING_WARNING = 'Cycles denoising can show faint seams at tile edges.';
export const WORKBENCH_TILING_WARNING =
  'Workbench renders each tile on its own: screen-space cavity, object outline and depth of field can show seams.';
export const COMPOSITOR_TILING_WARNING =
  'If the scene uses the compositor, each tile is composited on its own: glare, blur and defocus can show seams, ' +
  'and lens distortion, masks or transforms can come out wrong.';

/**
 * One line per engine, keyed by the generated `RenderEngineEnum`: a renamed,
 * removed or added engine is a compile error here, never a silently missing line.
 */
const ENGINE_TILING_WARNINGS: Record<RenderEngine, string> = {
  BLENDER_EEVEE_NEXT: EEVEE_TILING_WARNING,
  CYCLES: CYCLES_TILING_WARNING,
  WORKBENCH: WORKBENCH_TILING_WARNING,
};

/**
 * Seam warnings shown in the create form while a tile grid is chosen.
 * Information only: it never touches the form and never blocks submit.
 */
@Component({
  selector: 'app-tiling-warning',
  standalone: true,
  imports: [MatIconModule],
  template: `
    @if (lines().length) {
      <div class="tiling-warning" role="note">
        <mat-icon>warning</mat-icon>
        <ul>
          @for (line of lines(); track line) { <li>{{ line }}</li> }
        </ul>
      </div>
    }
  `,
  styles: [`
    .tiling-warning { display: flex; gap: 8px; align-items: flex-start; font-size: 13px; }
    .tiling-warning ul { margin: 0; padding-left: 16px; }
  `],
})
export class TilingWarningComponent {
  /** Render engine value from the form (a `RenderEngineEnum` value). */
  readonly engine = input<string | null | undefined>('');
  /** Chosen tile grid (`2x2` ... `5x5`); `null`, empty or `NONE` means no grid. */
  readonly grid = input<string | null | undefined>(null);
  /**
   * Whether the scene uses the compositor. `null` means unknown, which is the
   * case for every scene today, so the compositor line shows on every tiled
   * render. Hook for theme E: once the manager reads the scene at upload and
   * stores this flag on the asset, the create form passes it here and the line
   * shows only for scenes that use the compositor.
   */
  readonly usesCompositor = input<boolean | null>(null);

  readonly lines = computed<string[]>(() => {
    const grid = this.grid();
    if (!grid || grid === 'NONE') return [];
    const lines: string[] = [];
    const engine = this.engine();
    if (engine && Object.hasOwn(ENGINE_TILING_WARNINGS, engine)) {
      lines.push(ENGINE_TILING_WARNINGS[engine as RenderEngine]);
    }
    if (this.usesCompositor() !== false) lines.push(COMPOSITOR_TILING_WARNING);
    return lines;
  });
}
