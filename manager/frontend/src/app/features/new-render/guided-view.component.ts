// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import {
  Component, ElementRef, Injector, OnChanges, SimpleChanges, afterNextRender, inject, input, output, viewChild,
} from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { StepListComponent } from '../../shared/step-list.component';
import { CheckStepComponent } from './check-step.component';
import { FilesGroupComponent } from './files-group.component';
import { QualityGroupComponent } from './quality-group.component';
import { RenderForm } from './render-form';
import {
  GroupId, Refusal, STEP_GROUPS, STEP_TITLES, StepId, formMissingText, groupInvalid, missingText, startText, stepsFor, touchGroup,
} from './render-form.summary';
import { WhatGroupComponent } from './what-group.component';

const ICONS: Record<StepId, string> = {
  scene: 'description', what: 'movie', quality: 'tune', video: 'videocam', check: 'flag',
};

/** One group at a time, with what most people need. The scene's own block is put in by the page. */
@Component({
  selector: 'app-guided-view',
  standalone: true,
  imports: [
    MatButtonModule, CheckStepComponent, FilesGroupComponent, QualityGroupComponent, StepListComponent, WhatGroupComponent,
  ],
  templateUrl: './guided-view.component.html',
  styles: [`h2 { outline: none; }`],
})
export class GuidedViewComponent implements OnChanges {
  readonly model = input.required<RenderForm | null>();
  /** The step the address names; `null` for none. */
  readonly step = input.required<StepId | null>();
  readonly showName = input(true);
  /** What the scene step still needs, before there is a render to set up. */
  readonly sceneNeeds = input('');
  readonly sceneText = input('');
  readonly blenderSeries = input<string | null>(null);
  readonly refusal = input<Refusal | null>(null);
  readonly submitting = input(false);

  readonly stepChange = output<StepId>();
  readonly start = output<void>();
  /** A group that no step shows is to be changed. */
  readonly advancedAsked = output<GroupId>();

  private readonly heading = viewChild<ElementRef<HTMLElement>>('heading');
  private readonly injector = inject(Injector);
  private readonly element = inject<ElementRef<HTMLElement>>(ElementRef);
  protected readonly titles = STEP_TITLES;
  protected readonly icons = ICONS;
  /** The furthest step that was shown; only the steps up to it count as done. */
  private shown = 0;

  ngOnChanges(changes: SimpleChanges): void {
    if (changes['step'] && !changes['step'].firstChange) {
      afterNextRender(() => this.heading()?.nativeElement.focus(), { injector: this.injector });
    }
  }

  get steps(): StepId[] { return stepsFor(this.model()); }

  /** The furthest step: none past the first one with a mistake, and none before the scene is read. */
  get reached(): number {
    const model = this.model();
    if (!model) return 0;
    const bad = this.steps.findIndex(step => step !== 'scene' && step !== 'check' && groupInvalid(model, STEP_GROUPS[step]));
    return bad < 0 ? this.steps.length - 1 : bad;
  }

  get current(): StepId {
    const steps = this.steps;
    const wanted = this.step() ?? 'scene';
    const index = steps.indexOf(wanted);
    // A step that is not there any more (no video for a picture): the next one.
    return steps[Math.min(index < 0 ? steps.indexOf('check') : index, this.reached)];
  }

  get seen(): number {
    this.shown = Math.max(this.shown, this.steps.indexOf(this.current));
    return Math.min(this.shown, this.reached);
  }

  get nextText(): string {
    const next = this.steps[this.steps.indexOf(this.current) + 1];
    return next === 'check' ? 'Next: check and start' : `Next: ${STEP_TITLES[next].toLowerCase()}`;
  }

  /** What keeps this step, or the start, from going on. */
  get needs(): string {
    const model = this.model();
    if (!model) return this.sceneNeeds();
    const current = this.current;
    if (current === 'scene') return '';
    return current === 'check' ? formMissingText(model) : missingText(model, STEP_GROUPS[current]);
  }

  get startText(): string { return startText(this.model()!); }

  back(): void { this.stepChange.emit(this.steps[this.steps.indexOf(this.current) - 1]); }

  next(): void {
    const model = this.model()!;
    const current = this.current;
    if (current !== 'scene' && current !== 'check' && groupInvalid(model, STEP_GROUPS[current])) {
      touchGroup(model, STEP_GROUPS[current]);
      this.focusFirstWrong();
      return;
    }
    this.stepChange.emit(this.steps[this.steps.indexOf(current) + 1]);
  }

  /** After a refused "Next": to the first field that says what is wrong. */
  private focusFirstWrong(): void {
    afterNextRender(() => {
      const host = this.element.nativeElement;
      const wrong = host.querySelector<HTMLElement>(
        '.mat-form-field-invalid input, .mat-form-field-invalid mat-select, input.ng-invalid, mat-select.ng-invalid');
      wrong?.focus();
    }, { injector: this.injector });
  }

  change(group: GroupId): void {
    const video = group === 'files' && this.model()!.renderType === 'animation';
    if (group === 'scene' || group === 'what' || group === 'quality') this.stepChange.emit(group);
    else if (video) this.stepChange.emit('video');
    else this.advancedAsked.emit(group);
  }
}
