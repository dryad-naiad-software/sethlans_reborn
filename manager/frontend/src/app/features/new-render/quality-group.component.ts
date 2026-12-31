// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, input } from '@angular/core';
import { ReactiveFormsModule } from '@angular/forms';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatRadioModule } from '@angular/material/radio';
import { MatSelectModule } from '@angular/material/select';
import { CyclesFeatureSet } from '../../core/services/scene-info.types';
import { RENDER_ENGINES } from '../projects/render-payload.util';
import { numberErrorText } from '../projects/job-create-form.validators';
import { NO_SCENE_NOTICE } from '../projects/scene-prefill.util';
import { PRESET_GROUP_LABELS, RESOLUTION_PRESETS, ResolutionGroup } from '../projects/resolution-presets';
import { RenderForm } from './render-form';
import {
  chooseSamples, chooseSize, finalSizeText, ownSamples, samplesChoice, sceneSize, sizeChoice, sizeText,
} from './size-choice.util';

/** The Cycles feature set choices (SC-FM-2); `SCENE` sends no `cycles.feature_set` key. */
const FEATURE_SETS: { value: CyclesFeatureSet; label: string }[] = [
  { value: 'SCENE', label: "Scene's own" },
  { value: 'SUPPORTED', label: 'Supported' },
  { value: 'EXPERIMENTAL', label: 'Experimental' },
];

const SIZE_GROUPS = (Object.keys(PRESET_GROUP_LABELS) as ResolutionGroup[]).map(group => ({
  label: PRESET_GROUP_LABELS[group], presets: RESOLUTION_PRESETS.filter(p => p.group === group),
}));

/** Size and quality: size and samples as choices; engine and feature set in advanced. */
@Component({
  selector: 'app-quality-group',
  standalone: true,
  imports: [ReactiveFormsModule, MatFormFieldModule, MatInputModule, MatRadioModule, MatSelectModule],
  templateUrl: './quality-group.component.html',
  styles: [`
    .final-size { margin: 0 0 14px; font-weight: 600; }
    .samples-choice { margin: 0 0 10px; padding: 0; border: 0; }
    legend { padding: 0; font-weight: 600; }
    mat-radio-group { display: flex; flex-wrap: wrap; gap: 0 14px; }
  `],
})
export class QualityGroupComponent {
  readonly model = input.required<RenderForm>();
  readonly advanced = input(false);
  readonly engines = RENDER_ENGINES;
  readonly featureSets = FEATURE_SETS;
  readonly groups = SIZE_GROUPS;
  readonly noSceneNotice = NO_SCENE_NOTICE;
  readonly numberErrorText = numberErrorText;

  get size(): string { return sizeChoice(this.model()); }
  get samples(): 'scene' | 'other' { return samplesChoice(this.model()); }
  get finalSize(): string { return finalSizeText(this.model()); }

  get sceneSizeText(): string {
    const own = sceneSize(this.model());
    return own ? sizeText(own.x, own.y, own.percentage) : '';
  }

  get sceneSamplesLabel(): string {
    const own = ownSamples(this.model());
    return own === null ? 'As in the scene' : `As in the scene (${own})`;
  }

  pickSize(choice: string): void { chooseSize(this.model(), choice); }
  pickSamples(choice: 'scene' | 'other'): void { chooseSamples(this.model(), choice); }
}
