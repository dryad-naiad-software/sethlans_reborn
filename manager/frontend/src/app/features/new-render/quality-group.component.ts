// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, input } from '@angular/core';
import { ReactiveFormsModule } from '@angular/forms';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatSelectModule } from '@angular/material/select';
import { CyclesFeatureSet } from '../../core/services/scene-info.types';
import { RENDER_ENGINES } from '../projects/render-payload.util';
import { numberErrorText } from '../projects/job-create-form.validators';
import { NO_SCENE_NOTICE, SCENE_DEFAULT_HINT } from '../projects/scene-prefill.util';
import { ResolutionInputComponent } from '../projects/resolution-input.component';
import { RenderForm } from './render-form';

/** The Cycles feature set choices (SC-FM-2); `SCENE` sends no `cycles.feature_set` key. */
const FEATURE_SETS: { value: CyclesFeatureSet; label: string }[] = [
  { value: 'SCENE', label: "Scene's own" },
  { value: 'SUPPORTED', label: 'Supported' },
  { value: 'EXPERIMENTAL', label: 'Experimental' },
];

/** Size and quality: size and samples; engine and feature set in advanced. */
@Component({
  selector: 'app-quality-group',
  standalone: true,
  imports: [ReactiveFormsModule, MatFormFieldModule, MatInputModule, MatSelectModule, ResolutionInputComponent],
  template: `
    @if (!model().scene) { <p class="hint scene-note" role="note">{{ noSceneNotice }}</p> }
    @if (model().engineNote; as note) { <p class="hint scene-note" role="note">{{ note }}</p> }
    <form [formGroup]="model().form" (submit)="$event.preventDefault()">
      <app-resolution-input [parentForm]="model().form" [startCustom]="!!model().scene" [showFinalSize]="model().isTiled"
        [keepMode]="model().resolutionShown" (left)="model().resolutionShown = true" />
      <div class="field-row">
        @if (model().form.controls.renderEngine.value !== 'WORKBENCH') {
          <mat-form-field><mat-label>Samples</mat-label>
            <input matInput type="number" formControlName="samples" />
            @if (model().scene && model().form.controls.samples.value == null) { <mat-hint>{{ sceneDefaultHint }}</mat-hint> }
            <mat-error>{{ numberErrorText(model().form.controls.samples) }}</mat-error>
          </mat-form-field>
        }
        @if (advanced()) {
          <mat-form-field><mat-label>Engine</mat-label>
            <mat-select formControlName="renderEngine" (selectionChange)="model().onEngineChange()">
              @for (e of engines; track e.value) { <mat-option [value]="e.value">{{ e.label }}</mat-option> }
            </mat-select></mat-form-field>
          @if (model().featureSetShown) {
            <mat-form-field><mat-label>Cycles Feature Set</mat-label>
              <mat-select formControlName="featureSet">
                @for (f of featureSets; track f.value) { <mat-option [value]="f.value">{{ f.label }}</mat-option> }
              </mat-select></mat-form-field>
          }
        }
      </div>
    </form>
  `,
})
export class QualityGroupComponent {
  readonly model = input.required<RenderForm>();
  readonly advanced = input(false);
  readonly engines = RENDER_ENGINES;
  readonly featureSets = FEATURE_SETS;
  readonly noSceneNotice = NO_SCENE_NOTICE;
  readonly sceneDefaultHint = SCENE_DEFAULT_HINT;
  readonly numberErrorText = numberErrorText;
}
