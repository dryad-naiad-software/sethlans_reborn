// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ChangeDetectionStrategy, Component, computed, inject, input, output } from '@angular/core';
import { RouterLink } from '@angular/router';
import { ProjectRender } from '../../core/services/project-renders.service';
import { ViewportService } from '../../core/services/viewport.service';
import { ProgressBarComponent } from '../../shared/progress-bar.component';
import { percentOf, progressText, stateText, stateTone } from '../../shared/project-card/project-card.util';
import { ProjectPictureComponent } from '../../shared/project-card/project-picture.component';
import { renderKey } from './project-page.store';
import { RenderButtonsComponent } from './render-buttons.component';
import { aboutText, besideText } from './render-text.util';

/** Another render of the project. Its name is a link over the whole row, which brings it to the top of the page. */
@Component({
  selector: 'app-render-row',
  standalone: true,
  imports: [RouterLink, ProgressBarComponent, ProjectPictureComponent, RenderButtonsComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <app-project-picture [render]="render()" [name]="render().name" />
    <div class="words">
      <div class="what">
        <a class="name" [routerLink]="[]" [queryParams]="{ render: key() }" (click)="chosen.emit($event)">{{ render().name }}</a>
        <div class="small">{{ about() }}</div>
      </div>
      <div class="how">
        <div class="state" [style.color]="'var(--' + tone() + ')'">{{ state() }}</div>
        <div class="small why" [title]="render().reason ?? ''">{{ note() }}</div>
      </div>
    </div>
    <app-progress-bar [percent]="percent()" [tone]="tone()" [name]="render().name" [spoken]="spoken()" />
    <app-render-buttons [render]="render()" [projectPaused]="projectPaused()" [projectId]="projectId()" [buttons]="viewport.phone() ? 0 : 1" (changed)="changed.emit()" />
  `,
  styles: [`
    :host {
      position: relative; display: grid; grid-template-columns: 84px minmax(0, 1fr) 120px 172px; gap: 24px; align-items: center;
    }
    app-project-picture { border-radius: 4px; }
    .words { display: grid; grid-template-columns: minmax(0, 3fr) minmax(0, 2fr); gap: 4px 24px; }
    .name { color: var(--ink); font-weight: 600; text-decoration: none; overflow-wrap: anywhere; }
    .name::after { content: ''; position: absolute; inset: -12px -16px; border-radius: 8px; }
    :host .name:focus-visible { outline: none; }
    .name:focus-visible::after { outline: 2px solid var(--run); outline-offset: -2px; }
    :host(:hover) .name { text-decoration: underline; }
    .small { color: var(--dim); font-size: 13px; }
    .state { font-weight: 600; }
    .why { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    app-render-buttons { position: relative; z-index: 1; justify-content: flex-end; }
    @media (max-width: 1099.98px) { :host { grid-template-columns: 84px minmax(0, 1fr) 172px; } app-progress-bar { display: none; } }
    @media (max-width: 599.98px) {
      :host { grid-template-columns: 84px minmax(0, 1fr) auto; gap: 16px; }
      .words { grid-template-columns: minmax(0, 1fr); gap: 0; }
      .why { white-space: normal; display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; }
    }
  `],
})
export class RenderRowComponent {
  protected readonly viewport = inject(ViewportService);

  readonly render = input.required<ProjectRender>();
  readonly projectId = input.required<string>();
  readonly projectPaused = input(false);

  readonly changed = output<void>();
  readonly chosen = output<MouseEvent>();

  protected readonly key = computed(() => renderKey(this.render()));
  protected readonly about = computed(() => aboutText(this.render()));
  protected readonly state = computed(() => stateText(this.render().state));
  protected readonly tone = computed(() => stateTone(this.render().state));
  protected readonly percent = computed(() => percentOf(this.render()));
  /** A failed render says why. */
  protected readonly note = computed(() => this.render().reason ?? (besideText(this.render(), this.projectPaused())
    || (this.percent() ? progressText(this.render()) : '')));
  protected readonly spoken = computed(() => [this.state(), progressText(this.render())].filter(Boolean).join(', '));
}
