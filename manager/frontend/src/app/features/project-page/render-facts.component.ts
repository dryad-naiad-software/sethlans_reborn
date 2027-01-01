// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { attemptNote } from '../../core/services/job-attempt.util';
import { Job } from '../../core/services/job.service';
import { ProjectRender } from '../../core/services/project-renders.service';
import { SequenceSubmission } from '../../core/services/sequence.types';
import { ProgressBarComponent } from '../../shared/progress-bar.component';
import { percentOf, progressText, spokenText, stateTone } from '../../shared/project-card/project-card.util';
import { RenderButtonsComponent } from './render-buttons.component';
import { aboutText, besideText, factsOf, headline, reasonText, sizeText } from './render-text.util';
import { ShowLogComponent } from './show-log.component';

/** Beside the picture: what the render is, how it stands, and what to do with it next. */
@Component({
  selector: 'app-render-facts',
  standalone: true,
  imports: [MatButtonModule, ProgressBarComponent, RenderButtonsComponent, ShowLogComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <h2 tabindex="-1" class="name">{{ render().name }}</h2>
    <div class="about">{{ about() }}</div>
    <div class="how">
      <span class="state" [style.color]="'var(--' + tone() + ')'">{{ state() }}</span>
      <span class="note">{{ note() }}</span>
    </div>
    <app-progress-bar [percent]="percent()" [tone]="tone()" [name]="render().name" [spoken]="spoken()" />
    @if (reason(); as text) { <p class="reason" tabindex="0" role="group" aria-label="Why it failed">{{ text }}</p> }
    @if (render().kind === 'single' && render().state === 'failed') {
      <app-show-log class="log" [job]="+render().id" [name]="render().name" [title]="render().name" />
    }
    @for (hint of hints(); track hint) { <p class="hint">{{ hint }}</p> }
    <dl>
      @for (fact of facts(); track fact.label) {
        <div>
          <dt>{{ fact.label }}</dt><dd>{{ fact.value }}</dd>
          @if (fact.label === 'Failed' && render().first_failure) { <dd class="failure" [title]="render().first_failure">{{ render().first_failure }}</dd> }
        </div>
      }
    </dl>
    <div class="buttons">
      @if (resumeProject()) {
        <button mat-stroked-button type="button" class="resume-project" (click)="projectResumed.emit()">Resume project</button>
      }
      <app-render-buttons [render]="render()" [projectPaused]="projectPaused()" [projectId]="projectId()" [full]="true" [buttons]="resumeProject() ? 1 : 2"
        [extraText]="againText()" (changed)="changed.emit()" (extra)="again.emit()" />
    </div>
  `,
  styles: [`
    :host { display: flex; flex-direction: column; min-width: 0; padding: 20px 22px; }
    .name { margin: 0; font-size: 19px; line-height: 1.35; overflow-wrap: anywhere; scroll-margin-top: 80px; }
    .name:focus { outline: none; }
    .about, .note, .hint { color: var(--dim); font-size: 13px; }
    .how { display: flex; flex-wrap: wrap; align-items: baseline; justify-content: space-between; column-gap: 12px; margin: 16px 0 8px; }
    .state { font-size: 16px; font-weight: 600; }
    .reason { max-height: 96px; margin: 10px 0 0; overflow-y: auto; color: var(--bad); font-size: 13px; white-space: pre-line; overflow-wrap: anywhere; }
    .log { margin-left: -12px; }
    .hint { margin: 8px 0 0; overflow-wrap: anywhere; }
    dl { margin: 14px 0; font-size: 14px; }
    dl div { display: flex; justify-content: space-between; gap: 16px; padding: 3px 0; }
    dt { color: var(--dim); }
    dd { min-width: 0; margin: 0; text-align: right; overflow-wrap: anywhere; }
    dl div:has(.failure) { flex-wrap: wrap; row-gap: 0; }
    dd.failure {
      display: -webkit-box; flex-basis: 100%; overflow: hidden; -webkit-box-orient: vertical; -webkit-line-clamp: 3;
      color: var(--bad); font-size: 13px; text-align: left;
    }
    .buttons { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-top: auto; }
    .buttons > *, .buttons ::ng-deep .step { flex: 1 1 auto; }
    .buttons ::ng-deep .step { padding: 0 12px; white-space: nowrap; }
  `],
})
export class RenderFactsComponent {
  readonly render = input.required<ProjectRender>();
  readonly projectId = input.required<string>();
  readonly projectPaused = input(false);
  /** This person may resume the project. */
  readonly mayResume = input(false);
  /** The record of a sequence or of a single render, once it is known. */
  readonly version = input<SequenceSubmission | null>(null);
  readonly job = input<Job | null>(null);
  /** The menu's entry for a new render with the same settings; '' for none. */
  readonly againText = input('');

  readonly changed = output<void>();
  readonly projectResumed = output<void>();
  readonly again = output<void>();

  protected readonly about = computed(() => [aboutText(this.render()), sizeText(this.render())].filter(Boolean).join(', '));
  protected readonly state = computed(() => headline(this.render()));
  protected readonly tone = computed(() => stateTone(this.render().state));
  protected readonly note = computed(() => besideText(this.render(), this.projectPaused()));
  protected readonly reason = computed(() => reasonText(this.render()));
  protected readonly percent = computed(() => percentOf(this.render()));
  protected readonly spoken = computed(() => spokenText(this.state(), progressText(this.render()), this.note()));
  protected readonly facts = computed(() => factsOf(this.render(), this.version()));
  /** The project holds its renders, so resuming one of them would do nothing. */
  protected readonly resumeProject = computed(() => this.projectPaused() && this.mayResume()
    && ['paused', 'waiting', 'rendering'].includes(this.render().state));
  /** Why it waits, and where it failed before. */
  protected readonly hints = computed(() => {
    const job = this.job();
    return [this.version()?.routing_note, job?.routing_note, job && job.status !== 'ERROR' ? attemptNote(job) : null]
      .filter((text): text is string => !!text);
  });
}
