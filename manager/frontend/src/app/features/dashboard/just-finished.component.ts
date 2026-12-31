// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ChangeDetectionStrategy, Component, input } from '@angular/core';
import { RouterLink } from '@angular/router';
import { ProjectDetail } from '../../core/services/project.service';
import { ProjectPictureComponent } from '../../shared/project-card/project-picture.component';
import { shortTime } from '../../shared/time-text.util';

/** The projects whose render finished last, as small pictures. */
@Component({
  selector: 'app-just-finished',
  standalone: true,
  imports: [RouterLink, ProjectPictureComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <ul role="list">
      @for (project of projects(); track project.id) {
        <li>
          <app-project-picture [render]="project.current_render" [name]="project.name" />
          <a [routerLink]="['/projects', project.id]">{{ project.name }}</a>
          <div class="time">{{ time(project) }}</div>
        </li>
      }
    </ul>
  `,
  styles: [`
    ul { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 14px; margin: 0; padding: 0; list-style: none; }
    li { position: relative; }
    app-project-picture { margin-bottom: 6px; border-radius: 7px; }
    a { color: var(--ink); font-size: 14px; font-weight: 600; text-decoration: none; overflow-wrap: anywhere; }
    a::after { content: ''; position: absolute; inset: 0; border-radius: 7px; }
    a:hover { text-decoration: underline; }
    :host a:focus-visible { outline: none; }
    a:focus-visible::after { outline: 2px solid var(--run); outline-offset: 2px; }
    .time { color: var(--dim); font-size: 13px; }
    @media (max-width: 599.98px) { ul { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
  `],
})
export class JustFinishedComponent {
  readonly projects = input.required<ProjectDetail[]>();

  protected time(project: ProjectDetail): string { return shortTime(project.current_render?.finished_at); }
}
