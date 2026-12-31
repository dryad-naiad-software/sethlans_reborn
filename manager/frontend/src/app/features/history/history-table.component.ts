// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ChangeDetectionStrategy, Component, input } from '@angular/core';
import { RouterLink } from '@angular/router';
import { HistoryEntry } from '../../core/services/render-history.service';
import { ProjectPictureComponent } from '../../shared/project-card/project-picture.component';
import { dayAndTime } from '../../shared/time-text.util';
import { renderText, resultText, resultTone, tookText } from './history-text.util';

/** The tries, one line each; on a narrow page the parts of a line stand below each other. */
@Component({
  selector: 'app-history-table',
  standalone: true,
  imports: [RouterLink, ProjectPictureComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <!-- The roles are written out because a table shown as a grid loses its own. -->
    <table role="table" aria-label="Renders that ended, newest first">
      <thead role="rowgroup">
        <tr role="row">
          <th role="columnheader" scope="col"><span class="cdk-visually-hidden">Picture</span></th>
          <th role="columnheader" scope="col">Project</th>
          <th role="columnheader" scope="col">Machine</th>
          <th role="columnheader" scope="col">Ended</th>
          <th role="columnheader" scope="col">Time</th>
          <th role="columnheader" scope="col">Result</th>
        </tr>
      </thead>
      <tbody role="rowgroup">
        @for (entry of entries(); track entry.id) {
          <tr role="row" class="try">
            <td role="cell" class="picture">
              <app-project-picture [render]="{ kind: entry.render_kind, thumbnail: entry.thumbnail }" [name]="entry.render_name"
                                   [alt]="'Picture of ' + what(entry)" />
            </td>
            <th role="rowheader" scope="row" class="what" tabindex="-1">
              @if (entry.project) {
                <a class="project" [routerLink]="['/projects', entry.project]"
                   [queryParams]="entry.render ? { render: entry.render_kind + '-' + entry.render } : {}">{{ entry.project_name }}</a>
              } @else {
                <span class="project">{{ entry.project_name }}</span>
              }
              <span class="more">{{ what(entry) }}</span>
            </th>
            <td role="cell" class="machine">
              <span>{{ entry.machine }}</span>
              @if (entry.rendered_on) {<span class="more">{{ entry.rendered_on }}</span>}
            </td>
            <td role="cell" class="ended"><time [attr.datetime]="entry.ended_at">{{ ended(entry) }}</time></td>
            <td role="cell" class="took">{{ took(entry) }}</td>
            <td role="cell" class="result" [style.color]="'var(--' + tone(entry) + ')'">{{ result(entry) }}</td>
          </tr>
        }
      </tbody>
    </table>
  `,
  styles: [`
    :host { display: block; container: history / inline-size; }
    table { width: 100%; border: 1px solid var(--line); border-spacing: 0; border-radius: 8px; background: var(--card); }
    th, td { padding: 9px 12px; text-align: left; vertical-align: middle; font-weight: 400; }
    thead th { color: var(--dim); font-size: 13px; font-weight: 600; }
    tbody th, tbody td { border-top: 1px solid var(--line); }
    tr > :first-child { width: 84px; padding-left: 20px; }
    tr > :last-child { padding-right: 20px; }
    app-project-picture { border-radius: 4px; }
    .what, .machine { overflow-wrap: anywhere; }
    .what { outline: none; }
    .project { color: var(--ink); font-weight: 600; text-decoration: none; }
    a.project:hover { text-decoration: underline; }
    .more { display: block; color: var(--dim); font-size: 13px; }
    .result { font-weight: 600; }
    @container history (max-width: 760px) {
      table, tbody { display: block; }
      thead { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
      .try { display: grid; grid-template-columns: 84px auto minmax(0, 1fr); gap: 2px 14px; padding: 12px 16px; }
      .try + .try { border-top: 1px solid var(--line); }
      .try > th, .try > td { padding: 0; border: 0; }
      .picture { grid-row: 1 / span 4; }
      .what, .machine, .ended { grid-column: 2 / -1; }
      .result { grid-area: 2 / 2; }
      .took { grid-area: 2 / 3; }
      .machine { display: flex; flex-wrap: wrap; column-gap: 4px; }
      .machine > * { min-width: 0; }
      .machine > :not(:last-child)::after { content: ','; }
      .machine, .ended, .took { color: var(--dim); font-size: 13px; }
      .took { align-self: center; }
    }
  `],
})
export class HistoryTableComponent {
  readonly entries = input.required<readonly HistoryEntry[]>();
  /** The day it is, as `Date.toDateString()`: "today" becomes "yesterday" on a page that stays open. */
  readonly today = input.required<string>();

  protected readonly what = renderText;
  protected readonly took = tookText;
  protected readonly result = resultText;
  protected readonly tone = resultTone;
  protected ended({ ended_at }: HistoryEntry): string { return dayAndTime(ended_at, new Date(this.today())); }
}
