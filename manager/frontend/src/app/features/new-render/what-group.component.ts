// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, input } from '@angular/core';
import { ReactiveFormsModule } from '@angular/forms';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatSelectModule } from '@angular/material/select';
import { RenderType } from '../projects/job-create-form.types';
import { ANIMATION_TILING_OPTIONS, TILING_OPTIONS } from '../projects/render-payload.util';
import { EndFrameErrorStateMatcher } from '../projects/job-create-form.validators';
import { FRAME_TOO_HIGH_ERROR, NEGATIVE_FRAME_ERROR } from '../projects/scene-prefill.util';
import { RenderForm } from './render-form';
import { RenderWarningsComponent } from './render-warnings.component';

const KINDS: { value: RenderType; title: string; detail: string }[] = [
  { value: 'animation', title: 'Animation', detail: 'a range of frames' },
  { value: 'single', title: 'One picture', detail: 'a single frame' },
  { value: 'tiled', title: 'One large picture', detail: 'split over the machines' },
];

/** What to render: the kind, its frames or tiles, and the render's name. */
@Component({
  selector: 'app-what-group',
  standalone: true,
  imports: [ReactiveFormsModule, MatFormFieldModule, MatInputModule, MatSelectModule, RenderWarningsComponent],
  templateUrl: './what-group.component.html',
  styles: [`
    fieldset { display: flex; flex-wrap: wrap; gap: 14px; margin: 0 0 16px; padding: 0; border: 0; }
    .kind {
      flex: 1 1 170px; padding: 14px; border: 1px solid var(--line); border-radius: 8px; cursor: pointer;
      span { display: block; color: var(--dim); font-size: 13px; }
    }
    .kind.chosen { border-color: var(--run); box-shadow: 0 0 0 1px var(--run); }
    .kind:focus-within { outline: 2px solid var(--run); outline-offset: 2px; }
    .kind input { position: absolute; opacity: 0; width: 1px; height: 1px; }
    .field-row { align-items: flex-start; row-gap: 14px; }
    .from-scene { margin-top: 10px; }
    .frames [matTextSuffix] { white-space: nowrap; }
    .field-wide { margin-bottom: 8px; }
    @media (max-width: 599.98px) {
      .frames { column-gap: 8px; }
      .frames > * { flex: 1 1 0; }
      .frames > .split { flex-basis: 100%; }
      .frames [matTextSuffix] { display: none; }
    }
  `],
})
export class WhatGroupComponent {
  readonly model = input.required<RenderForm>();
  /** Everything, not only what most people need. */
  readonly advanced = input(false);
  /** The render has a name of its own; a new project's first render is named like the project. */
  readonly showName = input(true);

  readonly kinds = KINDS;
  readonly tilingOptions = TILING_OPTIONS;
  readonly animTilingOptions = ANIMATION_TILING_OPTIONS;
  readonly negativeFrameError = NEGATIVE_FRAME_ERROR;
  readonly frameTooHighError = FRAME_TOO_HIGH_ERROR;
  readonly endFrameMatcher = new EndFrameErrorStateMatcher();
}
