// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, computed, input } from '@angular/core';
import { MatExpansionModule } from '@angular/material/expansion';
import { MatIconModule } from '@angular/material/icon';
import { SceneInfo } from '../../core/services/scene-info.types';
import { RENDER_ENGINES } from './render-payload.util';
import { SCENE_DEFAULT_HINT, sceneVersionError } from './scene-prefill.util';

export interface SceneSummaryRow {
  label: string;
  value: string;
}

/** Text of a value the read could not get. */
const UNKNOWN = '—';

function text(value: string | number | null | undefined): string {
  return value === null || value === undefined || value === '' ? UNKNOWN : String(value);
}

/** The samples Blender renders the scene with; an unset value is the scene's (Blender's) default. */
function samplesText(info: SceneInfo): string {
  if (info.engine_choice === 'CYCLES') return info.cycles_samples === null ? SCENE_DEFAULT_HINT : String(info.cycles_samples);
  if (info.engine_choice === 'BLENDER_EEVEE_NEXT') {
    return info.eevee_samples === null ? SCENE_DEFAULT_HINT : String(info.eevee_samples);
  }
  return UNKNOWN;
}

/** The summary lines of SC-FM-1: scene, engine, frames, resolution × scale, samples, camera, saved with. */
export function sceneSummaryRows(info: SceneInfo): SceneSummaryRow[] {
  const frames = info.frame_start === null && info.frame_end === null ? UNKNOWN
    : `${text(info.frame_start)} to ${text(info.frame_end)}, step ${text(info.frame_step)}, current ${text(info.frame_current)}`;
  const resolution = info.resolution_x === null && info.resolution_y === null ? UNKNOWN
    : `${text(info.resolution_x)} × ${text(info.resolution_y)} at ${text(info.resolution_percentage)} %`;
  return [
    { label: 'Scene', value: text(info.scene_name) },
    { label: 'Engine', value: text(RENDER_ENGINES.find(e => e.value === info.engine_choice)?.label ?? info.engine) },
    { label: 'Frames', value: frames },
    { label: 'Resolution', value: resolution },
    { label: 'Samples', value: samplesText(info) },
    { label: 'Camera', value: info.camera_name ?? 'none' },
    { label: 'Saved with', value: info.saved_with ? `Blender ${info.saved_with}` : UNKNOWN },
  ];
}

/**
 * What the scene read found (Blender scenes SC-FM-1): the summary, the
 * warnings, the missing external files (collapsed) and the version error.
 */
@Component({
  selector: 'app-scene-summary',
  standalone: true,
  imports: [MatExpansionModule, MatIconModule],
  template: `
    @if (versionError(); as error) {
      <p class="scene-error" role="alert"><mat-icon>error</mat-icon> {{ error }}</p>
    }
    <dl class="summary">
      @for (row of rows(); track row.label) {
        <dt>{{ row.label }}</dt><dd>{{ row.value }}</dd>
      }
    </dl>
    @if (info().warnings.length) {
      <ul class="warnings" role="note">
        @for (w of info().warnings; track $index) { <li><mat-icon>warning</mat-icon> {{ w }}</li> }
      </ul>
    }
    @if (info().outside_files.length) {
      <mat-expansion-panel class="outside">
        <mat-expansion-panel-header>
          <mat-panel-title>Files outside the scene's folder ({{ info().outside_files.length }})</mat-panel-title>
        </mat-expansion-panel-header>
        <p>A machine renders only with files inside the scene's folder. Pack these into the scene, or upload a zip that holds them.</p>
        <ul>
          @for (file of info().outside_files; track $index) { <li><code>{{ file.path }}</code> ({{ file.kind }}): {{ file.reason }}</li> }
        </ul>
      </mat-expansion-panel>
    }
    @if (info().outside_unchecked; as count) {
      <p class="unchecked">{{ count }} {{ count === 1 ? 'path' : 'paths' }} in the scene could not be checked.</p>
    }
    @if (missingCount()) {
      <mat-expansion-panel class="missing">
        <mat-expansion-panel-header>
          <mat-panel-title>Missing files ({{ missingCount() }})</mat-panel-title>
        </mat-expansion-panel-header>
        <ul>
          @for (m of info().missing_files; track $index) {
            <li><code>{{ m.path }}</code> ({{ m.kind }}): {{ m.reason }}</li>
          }
          @if (info().missing_more) { <li>and {{ info().missing_more }} more</li> }
        </ul>
      </mat-expansion-panel>
    }
  `,
  styles: [`
    .summary { display: grid; grid-template-columns: max-content 1fr; gap: 4px 12px; margin: 8px 0; }
    .summary dt { font-weight: 600; }
    .summary dd { margin: 0; overflow-wrap: anywhere; }
    .warnings { list-style: none; padding: 0; margin: 8px 0; font-size: 13px; }
    .warnings li, .scene-error { display: flex; gap: 6px; align-items: flex-start; }
    .warnings mat-icon, .scene-error mat-icon { flex: none; }
    .scene-error { color: var(--bad); margin: 8px 0; }
    .missing ul, .outside ul { margin: 0; padding-left: 16px; font-size: 13px; overflow-wrap: anywhere; }
  `],
})
export class SceneSummaryComponent {
  readonly info = input.required<SceneInfo>();
  /** The project's Blender series, for the version error (SC-UP-6). */
  readonly blenderSeries = input<string | null>(null);

  readonly rows = computed(() => sceneSummaryRows(this.info()));
  readonly versionError = computed(() => sceneVersionError(this.info(), this.blenderSeries()));
  readonly missingCount = computed(() => this.info().missing_files.length + this.info().missing_more);
}
