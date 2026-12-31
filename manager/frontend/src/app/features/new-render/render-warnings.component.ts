// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, input } from '@angular/core';
import { TilingWarningComponent } from '../projects/tiling-warning.component';
import { RenderForm } from './render-form';

/** The seam warnings of a picture split into tiles, and what had to change with it. */
@Component({
  selector: 'app-render-warnings',
  standalone: true,
  imports: [TilingWarningComponent],
  template: `
    @if (model().notice) { <p class="hint notice" role="status">{{ model().notice }}</p> }
    <app-tiling-warning [engine]="model().form.controls.renderEngine.value"
      [usesCompositor]="model().scene?.uses_compositor ?? null" [grid]="grid()" />
  `,
})
export class RenderWarningsComponent {
  readonly model = input.required<RenderForm>();

  protected grid(): string | null {
    const { tilingConfig, animTilingConfig } = this.model().form.controls;
    const type = this.model().renderType;
    return type === 'tiled' ? tilingConfig.value : type === 'animation' ? animTilingConfig.value : null;
  }
}
