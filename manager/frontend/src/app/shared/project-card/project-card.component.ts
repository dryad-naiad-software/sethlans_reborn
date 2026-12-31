// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ChangeDetectionStrategy, Component, computed, inject, input, output } from '@angular/core';
import { RouterLink } from '@angular/router';
import { AuthService } from '../../core/services/auth.service';
import { ProjectDetail } from '../../core/services/project.service';
import { otherOwner } from '../owner-text.util';
import { ProgressBarComponent } from '../progress-bar.component';
import { ProjectCardMenuComponent } from './project-card-menu.component';
import { cardText } from './project-card.util';
import { ProjectPictureComponent } from './project-picture.component';

/**
 * A project as a card: its picture and how its current render stands. The link is the name, stretched
 * over the whole card; the menu lies above it, so neither is inside the other.
 */
@Component({
  selector: 'app-project-card',
  standalone: true,
  imports: [RouterLink, ProgressBarComponent, ProjectPictureComponent, ProjectCardMenuComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <app-project-picture [render]="project().current_render" [name]="project().name" />
    <div class="body">
      <div class="top">
        <a class="name" [routerLink]="['/projects', project().id]">{{ project().name }}</a>
        <app-project-card-menu [project]="project()" (changed)="changed.emit()" (deleted)="deleted.emit()" />
      </div>
      <div class="about">{{ text().about }}@if (owner(); as name) {<span class="owner">, by {{ name }}</span>}</div>
      <div class="how">
        <span class="state" [style.color]="'var(--' + text().tone + ')'">{{ state() }}</span>
        <span class="note">{{ text().note }}</span>
      </div>
      @if (text().percent !== null) {
        <app-progress-bar class="bar" [percent]="text().percent!" [tone]="text().tone" [name]="project().name" [spoken]="spoken()" />
      } @else {
        <div class="empty"></div>
      }
    </div>
  `,
  styles: [`
    :host {
      position: relative; display: flex; flex-direction: column; box-sizing: border-box; height: 100%; min-width: 0;
      border: 1px solid var(--line); border-radius: 8px; background: var(--card);
    }
    :host:hover { border-color: var(--edge); }
    app-project-picture { border-radius: 7px 7px 0 0; }
    .body { display: flex; flex-direction: column; flex: 1; padding: 13px 16px 17px; }
    .top { display: flex; align-items: flex-start; justify-content: space-between; gap: 8px; }
    .name {
      min-width: 0; color: var(--ink); font-size: 16px; font-weight: 600; text-decoration: none; overflow-wrap: anywhere;
    }
    .name::after { content: ''; position: absolute; inset: 0; border-radius: 8px; }
    :host .name:focus-visible { outline: none; }
    .name:focus-visible::after { outline: 2px solid var(--run); outline-offset: 2px; }
    app-project-card-menu { position: relative; z-index: 1; margin: -4px -8px -4px 0; }
    .about { margin-bottom: 9px; color: var(--dim); font-size: 13px; overflow-wrap: anywhere; }
    .how {
      display: flex; flex-wrap: wrap; align-items: baseline; justify-content: space-between; column-gap: 12px;
      margin: auto 0 8px;
    }
    .state { font-weight: 600; }
    .note { color: var(--dim); font-size: 13px; }
    .empty { height: 7px; }
  `],
})
export class ProjectCardComponent {
  private readonly auth = inject(AuthService);

  readonly project = input.required<ProjectDetail>();
  /** Shows how far a running render is where its state would only repeat the heading. */
  readonly showPercent = input(false);
  readonly changed = output<void>();
  readonly deleted = output<void>();

  protected readonly text = computed(() => cardText(this.project()));
  /** Admins see whose project it is, unless it is their own. */
  protected readonly owner = computed(() => otherOwner(this.project(), this.auth));
  protected readonly state = computed(() => {
    const render = this.project().current_render;
    return this.showPercent() && render?.state === 'rendering' && render.total > 1
      ? `${this.text().percent}%` : this.text().state;
  });
  protected readonly spoken = computed(() => {
    const { state, progress, note } = this.text();
    return [state, progress, note].filter((part, index, all) => part && all.indexOf(part) === index).join(', ');
  });
}
