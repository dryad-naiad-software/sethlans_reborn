// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, input, output } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { KnownComputer } from '../../core/services/second-step.service';
import { dayAndTime, dayOnly } from '../../shared/time-text.util';

/** The computers that do not ask for the phone code for now. */
@Component({
  selector: 'app-known-computers',
  standalone: true,
  imports: [MatButtonModule],
  template: `
    <!-- The roles are written out because a table shown as cards loses its own. -->
    <table role="table" aria-labelledby="known-computers">
      <thead role="rowgroup">
        <tr role="row">
          <th role="columnheader" scope="col">Browser</th>
          <th role="columnheader" scope="col">Last used</th>
          <th role="columnheader" scope="col">Asks again on</th>
          <th role="columnheader" scope="col"><span class="cdk-visually-hidden">Actions</span></th>
        </tr>
      </thead>
      <tbody role="rowgroup">
        @for (computer of computers(); track computer.id) {
          <tr role="row" class="computer">
            <th role="rowheader" scope="row" class="name">
              <strong>{{ computer.browser }}</strong>&ngsp;
              @if (computer.this_computer) { <span class="dim">(this computer)</span> }
            </th>
            <td role="cell" class="used"><span class="label" aria-hidden="true">Last used</span>{{ time(computer.last_used_at) }}</td>
            <td role="cell" class="until"><span class="label" aria-hidden="true">Asks again on</span>{{ day(computer.expires_at) }}</td>
            <td role="cell" class="action">
              <button mat-button color="warn" type="button" class="forget" disabledInteractive [disabled]="busy()"
                      [attr.aria-label]="'Forget ' + computer.browser" (click)="forget.emit(computer)">Forget</button>
            </td>
          </tr>
        }
      </tbody>
    </table>
  `,
  styles: [`
    :host { display: block; container: known / inline-size; }
    table { width: 100%; border: 1px solid var(--line); border-spacing: 0; border-radius: 8px; background: var(--card); }
    th, td { padding: 9px 12px; text-align: left; font-weight: 400; overflow-wrap: anywhere; }
    thead th { color: var(--dim); font-size: 13px; font-weight: 600; }
    tbody th, tbody td { border-top: 1px solid var(--line); }
    tr > :first-child { padding-left: 20px; }
    strong { font-weight: 600; }
    .dim { color: var(--dim); }
    .computer .action { padding: 4px 8px; text-align: right; }
    .label { display: none; }
    @container known (max-width: 600px) {
      table, tbody { display: block; border: 0; background: none; }
      thead { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
      .computer {
        display: grid; grid-template-columns: repeat(auto-fill, minmax(135px, 1fr)); gap: 10px 16px;
        padding: 13px 16px; border: 1px solid var(--line); border-radius: 8px; background: var(--card);
      }
      .computer + .computer { margin-top: 14px; }
      .computer > th, .computer > td, .computer > .action { padding: 0; border: 0; }
      .computer > .name, .computer > .action { grid-column: 1 / -1; }
      .computer > .action { text-align: left; }
      .action button { margin-left: -12px; }
      .label { display: block; color: var(--dim); font-size: 13px; }
    }
  `],
})
export class KnownComputersComponent {
  readonly computers = input.required<KnownComputer[]>();
  readonly busy = input.required<boolean>();
  readonly forget = output<KnownComputer>();

  protected readonly time = dayAndTime;
  protected readonly day = dayOnly;
}
