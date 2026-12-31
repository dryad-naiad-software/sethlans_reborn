// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, input, output } from '@angular/core';
import { sceneVersionError } from '../projects/scene-prefill.util';
import { RenderForm } from './render-form';
import { GROUP_TITLES, GroupId, advancedOnly, groupText } from './render-form.summary';
import { RenderWarningsComponent } from './render-warnings.component';

/** The last step: one line per group with a way back to it, and what should be known before the start. */
@Component({
  selector: 'app-check-step',
  standalone: true,
  imports: [RenderWarningsComponent],
  template: `
    @for (line of lines(); track line.group) {
      <div class="group-line check-line">
        <h3>{{ line.title }}</h3>
        <span class="values">{{ line.text }}</span>
        <button type="button" class="change" [attr.aria-label]="'Change: ' + line.title" (click)="change.emit(line.group)">Change</button>
      </div>
    }
    @if (kept().length) {
      <p class="hint kept" role="note">Set in advanced mode and kept: {{ kept().join(', ') }}.</p>
    }
    @for (warning of warnings(); track warning) { <p class="scene-warning" role="note">{{ warning }}</p> }
    <app-render-warnings [model]="model()" />
  `,
  styles: [`
    .check-line { padding: 10px 0; border-bottom: 1px solid var(--line); }
    h3 { flex: 0 0 140px; margin: 0; font-size: 14px; }
    .change { border: 0; padding: 4px; background: none; color: var(--run); font: inherit; cursor: pointer; }
    .scene-warning { color: var(--hold); }
  `],
})
export class CheckStepComponent {
  readonly model = input.required<RenderForm>();
  /** The scene's line, which the form does not know. */
  readonly sceneText = input('');
  readonly blenderSeries = input<string | null>(null);
  readonly change = output<GroupId>();

  protected lines(): { group: GroupId; title: string; text: string }[] {
    const model = this.model();
    return (['scene', 'what', 'quality', 'files', 'machines'] as const).map(group => ({
      group, title: GROUP_TITLES[group], text: group === 'scene' ? this.sceneText() : groupText(model, group),
    }));
  }

  protected kept(): string[] { return advancedOnly(this.model()); }

  protected warnings(): string[] {
    const model = this.model();
    const scene = model.scene;
    const missing = scene ? scene.missing_files.length + scene.missing_more : 0;
    return [
      sceneVersionError(scene, this.blenderSeries()),
      missing ? `${missing} ${missing === 1 ? 'file' : 'files'} the scene names ${missing === 1 ? 'is' : 'are'} missing.` : null,
      model.engineNote,
      model.form.controls.generateVideo.value ? model.framerateNote : null,
    ].filter((text): text is string => !!text);
  }
}
