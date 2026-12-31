// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, ElementRef, Injector, afterNextRender, inject, input, output } from '@angular/core';
import { ReactiveFormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatCheckboxModule } from '@angular/material/checkbox';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatRadioModule } from '@angular/material/radio';
import { MatSelectModule } from '@angular/material/select';
import { Asset } from '../../core/services/asset.service';
import { PrioritySelectComponent } from '../../shared/priority-select.component';
import { VIDEO_PRESETS } from '../projects/render-payload.util';
import { SequenceForm } from './sequence-form';
import {
  SEQUENCE_TITLES, SequenceGroup, SequenceRefusal, groupText, invalidGroups, needsText, problemGroup, sequenceStartText,
} from './sequence-words';
import { ShotsReaderComponent } from './shots-reader.component';

type Folded = Exclude<SequenceGroup, 'what'>;

const PATHS = [
  { control: 'map', label: 'Map', example: '/Game/Maps/Main.Main' },
  { control: 'sequence', label: 'Level sequence', example: '/Game/Cinematics/Intro.Intro' },
  { control: 'preset', label: 'Movie Render Queue preset', example: '/Game/Presets/Final.Final' },
] as const;

/** A sequence render on one page: what to render open, the other groups folded to a line with their values. */
@Component({
  selector: 'app-sequence-view',
  standalone: true,
  imports: [
    ReactiveFormsModule, MatButtonModule, MatCheckboxModule, MatFormFieldModule, MatInputModule, MatRadioModule,
    MatSelectModule, PrioritySelectComponent, ShotsReaderComponent,
  ],
  templateUrl: './sequence-view.component.html',
  styles: [`
    fieldset { margin: 0 0 12px; padding: 0; border: 0; }
    legend { padding: 0; font-weight: 600; }
    mat-radio-group { display: flex; flex-wrap: wrap; gap: 0 14px; }
    .checks { display: flex; flex-direction: column; align-items: flex-start; margin-bottom: 8px; }
    .field-wide { margin-bottom: 8px; }
    h2:focus { outline: none; }
  `],
})
export class SequenceViewComponent {
  private readonly element = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly injector = inject(Injector);

  readonly model = input.required<SequenceForm>();
  readonly assets = input.required<Asset[]>();
  readonly preselect = input<string[] | null>(null);
  readonly autoRead = input(false);
  readonly refusal = input<SequenceRefusal | null>(null);
  readonly submitting = input(false);
  readonly start = output<void>();
  readonly cancelled = output<void>();

  readonly folded: readonly Folded[] = ['size', 'video', 'quality', 'machines'];
  readonly titles = SEQUENCE_TITLES;
  readonly paths = PATHS;
  readonly presets = Object.entries(VIDEO_PRESETS).map(([key, preset]) => ({ key, label: preset.label }));
  private readonly opened = new Set<Folded>();

  /** Once open, a group stays open: it must not fold away while a mistake in it is being put right. */
  isOpen(group: Folded): boolean {
    if (this.refusal()?.group === group || invalidGroups(this.model()).includes(group)) this.opened.add(group);
    return this.opened.has(group);
  }

  /** "Change" goes away with the line, so the focus moves to the group it opened. */
  open(group: Folded): void {
    this.opened.add(group);
    afterNextRender(() => this.element.nativeElement.querySelector<HTMLElement>(`.group-${group} h2`)?.focus(),
      { injector: this.injector });
  }

  text(group: Folded): string { return groupText(this.model(), group); }

  problems(group: SequenceGroup): string[] {
    return this.model().problems().filter(problem => problemGroup(problem) === group);
  }

  get needs(): string { return needsText(this.model()); }
  get startText(): string { return sequenceStartText(this.model()); }
}
