// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, computed, input } from '@angular/core';
import { MatIconModule } from '@angular/material/icon';
import { SceneInfo } from '../../core/services/scene-info.types';
import { RENDER_ENGINES } from '../projects/render-payload.util';
import { sceneVersionError } from '../projects/scene-prefill.util';
import { sceneSummaryRows } from '../projects/scene-summary.component';
import { sizeText } from './size-choice.util';

/** "Animation 0 to 48, 640 x 360, Cycles": what matters of a scene, as far as it was read. */
export function sceneLine(info: SceneInfo): string {
  const { frame_start: start, frame_end: end, frame_current: current } = info;
  const frames = start !== null && end !== null && end > start ? `Animation ${start} to ${end}`
    : current !== null ? `One picture, frame ${current}` : '';
  const size = sizeText(info.resolution_x, info.resolution_y, info.resolution_percentage ?? 100);
  const engine = RENDER_ENGINES.find(e => e.value === info.engine_choice)?.label ?? info.engine ?? '';
  return [frames, size, engine].filter(Boolean).join(', ');
}

/** A read scene, briefly: one line, everything that needs attention, and the values folded away. */
@Component({
  selector: 'app-scene-facts',
  standalone: true,
  imports: [MatIconModule],
  template: `
    <p class="scene-line">{{ line() }}</p>
    @if (versionError(); as error) {
      <p class="note bad-text" role="alert"><mat-icon aria-hidden="true">error</mat-icon><span>{{ error }}</span></p>
    }
    @for (warning of info().warnings; track $index) {
      <p class="note warning" role="note"><mat-icon aria-hidden="true">warning</mat-icon><span>{{ warning }}</span></p>
    }
    @if (info().missing_files.length || info().missing_more) {
      <div class="note warning missing" role="note">
        <mat-icon aria-hidden="true">warning</mat-icon>
        <div>Missing files:
          <ul>
            @for (file of info().missing_files; track $index) { <li><code>{{ file.path }}</code> ({{ file.kind }}): {{ file.reason }}</li> }
            @if (info().missing_more) { <li>and {{ info().missing_more }} more</li> }
          </ul>
        </div>
      </div>
    }
    @if (info().outside_files.length) {
      <div class="note warning outside" role="note">
        <mat-icon aria-hidden="true">warning</mat-icon>
        <div>A machine renders only with files inside the scene's folder. Pack these into the scene, or upload a zip that holds them:
          <ul>
            @for (file of info().outside_files; track $index) { <li><code>{{ file.path }}</code> ({{ file.kind }}): {{ file.reason }}</li> }
          </ul>
        </div>
      </div>
    }
    @if (info().outside_unchecked; as count) {
      <p class="note warning" role="note"><mat-icon aria-hidden="true">warning</mat-icon>
        <span>{{ count }} {{ count === 1 ? 'path' : 'paths' }} in the scene could not be checked.</span></p>
    }
    <details>
      <summary>Scene details</summary>
      <dl>
        @for (row of rows(); track row.label) { <dt>{{ row.label }}</dt><dd>{{ row.value }}</dd> }
      </dl>
    </details>
  `,
  styles: [`
    .scene-line { margin: 8px 0; }
    .note { display: flex; gap: 6px; align-items: flex-start; margin: 0 0 8px; font-size: 14px; }
    .note mat-icon { flex: none; width: 16px; height: 16px; font-size: 16px; line-height: 20px; }
    .warning { color: var(--hold); }
    ul { margin: 2px 0 0; padding-left: 16px; }
    details { margin-bottom: 14px; }
    summary { color: var(--run); cursor: pointer; }
    dl { display: grid; grid-template-columns: max-content 1fr; gap: 4px 12px; margin: 8px 0 0; }
    dt { font-weight: 600; }
    dd { margin: 0; }
  `],
})
export class SceneFactsComponent {
  readonly info = input.required<SceneInfo>();
  /** The project's Blender series, for the version error. */
  readonly blenderSeries = input<string | null>(null);

  protected readonly line = computed(() => sceneLine(this.info()));
  protected readonly rows = computed(() => sceneSummaryRows(this.info()));
  protected readonly versionError = computed(() => sceneVersionError(this.info(), this.blenderSeries()));
}
