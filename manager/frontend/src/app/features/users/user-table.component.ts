// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { DatePipe } from '@angular/common';
import { ChangeDetectionStrategy, Component, input } from '@angular/core';
import { UserRow } from '../../core/services/user-admin.service';
import { dayAndTime } from '../../shared/time-text.util';
import { UserMenuComponent } from './user-menu.component';
import { scenesText } from './user-text.util';

/** The accounts that are in: a table, on a narrow page a card for each. */
@Component({
  selector: 'app-user-table',
  standalone: true,
  imports: [DatePipe, UserMenuComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <!-- The roles are written out because a table shown as cards loses its own. -->
    <table role="table" aria-label="People">
      <thead role="rowgroup">
        <tr role="row">
          <th role="columnheader" scope="col">Name</th>
          <th role="columnheader" scope="col">Role</th>
          <th role="columnheader" scope="col">Status</th>
          <th role="columnheader" scope="col">Projects</th>
          <th role="columnheader" scope="col">Scenes</th>
          <th role="columnheader" scope="col">May use Unreal</th>
          <th role="columnheader" scope="col">Phone code</th>
          <th role="columnheader" scope="col">Last sign-in</th>
          <th role="columnheader" scope="col"><span class="cdk-visually-hidden">Actions</span></th>
        </tr>
      </thead>
      <tbody role="rowgroup">
        @for (user of users(); track user.id) {
          <tr role="row" class="user" [attr.data-name]="user.username">
            <th role="rowheader" scope="row" class="name-cell">
              <span class="name">{{ user.username }}</span>
              @if (user.username === me()) { <span class="you"> (you)</span> }
              @if (user.email) { <span class="more email">{{ user.email }}</span> }
              <span class="more created">created {{ user.created_at | date:'mediumDate' }}</span>
            </th>
            <td role="cell" class="role-cell"><span class="label" aria-hidden="true">Role</span>{{ user.role === 'admin' ? 'Admin' : 'Person' }}</td>
            <td role="cell" class="state-cell" [class.off]="user.state !== 'active'">
              <span class="label" aria-hidden="true">Status</span><span class="state">{{ user.state === 'active' ? 'Active' : 'Switched off' }}</span>
            </td>
            <td role="cell" class="projects-cell"><span class="label" aria-hidden="true">Projects</span>{{ user.project_count }}</td>
            <td role="cell" class="scenes-cell"><span class="label" aria-hidden="true">Scenes</span>{{ scenes(user) }}</td>
            <td role="cell" class="unreal-cell">
              <span class="label" aria-hidden="true">May use Unreal</span>{{ user.role === 'admin' || user.may_send_unreal ? 'yes' : 'no' }}
            </td>
            <td role="cell" class="phone-code-cell">
              <span class="label" aria-hidden="true">Phone code</span>{{ user.second_step ? 'on' : 'off' }}
            </td>
            <td role="cell" class="sign-in-cell"><span class="label" aria-hidden="true">Last sign-in</span>{{ lastSignIn(user) }}</td>
            <td role="cell" class="menu-cell"><app-user-menu [user]="user" [own]="user.username === me()" /></td>
          </tr>
        }
      </tbody>
    </table>
  `,
  styles: [`
    :host { display: block; }
    table { width: 100%; border: 1px solid var(--line); border-spacing: 0; border-radius: 8px; background: var(--card); }
    th, td { padding: 9px 12px; text-align: left; vertical-align: middle; font-weight: 400; }
    thead th { color: var(--dim); font-size: 13px; font-weight: 600; }
    tbody th, tbody td { border-top: 1px solid var(--line); }
    tr > :first-child { padding-left: 20px; }
    tr > :last-child { width: 32px; padding-right: 14px; }
    .name { font-weight: 600; overflow-wrap: anywhere; }
    .you, .more { color: var(--dim); }
    .more { display: block; font-size: 13px; overflow-wrap: anywhere; }
    .state { color: var(--go); font-weight: 600; }
    .off .state { color: var(--bad); }
    .label { display: none; }
    @container people (max-width: 860px) {
      table, tbody { display: block; border: 0; background: none; }
      thead { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
      .user {
        position: relative; display: grid; grid-template-columns: repeat(auto-fill, minmax(135px, 1fr)); gap: 10px 16px;
        padding: 13px 16px; border: 1px solid var(--line); border-radius: 8px; background: var(--card);
      }
      .user + .user { margin-top: 14px; }
      .user > th, .user > td { padding: 0; border: 0; }
      .user > .name-cell { grid-column: 1 / -1; padding-right: 48px; }
      .menu-cell { position: absolute; top: 8px; right: 10px; }
      .label { display: block; color: var(--dim); font-size: 13px; }
    }
  `],
})
export class UserTableComponent {
  readonly users = input.required<readonly UserRow[]>();
  /** The name of the admin who looks at the page. */
  readonly me = input<string>();
  /** The scene space of a person in GB; null: no limit, or not known. */
  readonly limit = input.required<number | null>();

  protected scenes(user: UserRow): string { return scenesText(user, this.limit()); }

  protected lastSignIn(user: UserRow): string { return dayAndTime(user.last_login) || 'never'; }
}
