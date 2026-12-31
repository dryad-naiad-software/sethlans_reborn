// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, computed, inject } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { MatButtonModule } from '@angular/material/button';
import { RouterLink } from '@angular/router';
import { catchError, of } from 'rxjs';
import { SupportedVersionService } from '../../core/services/supported-version.service';
import { AboutSettingsComponent } from './about-settings.component';
import { AccountSettingsComponent } from './account-settings.component';
import { QueueSettingComponent } from './queue-setting.component';
import { SettingRowComponent } from './setting-row.component';
import { ShareSettingComponent } from './share-setting.component';

/** The Settings page: everything an admin sets for the whole farm. */
@Component({
  selector: 'app-settings',
  standalone: true,
  imports: [
    RouterLink, MatButtonModule, AboutSettingsComponent, AccountSettingsComponent, QueueSettingComponent,
    SettingRowComponent, ShareSettingComponent,
  ],
  template: `
    <div class="page-head">
      <div>
        <h1>Settings</h1>
        <p class="sentence">A switch counts at once, a text once you save it.</p>
      </div>
    </div>
    <div class="groups">
      <h2>Rendering</h2>
      <div class="panel settings">
        <app-queue-setting />
        <app-setting-row key="versions" title="Blender versions" text="Which versions the farm keeps ready.">
          <a mat-stroked-button routerLink="/settings/blender" class="versions"
             [attr.aria-label]="'Blender versions: ' + versions()">{{ versions() }}</a>
        </app-setting-row>
      </div>
      <h2>Accounts</h2>
      <app-account-settings />
      <h2>Unreal projects</h2>
      <div class="panel settings"><app-share-setting /></div>
      <h2>This Sethlans</h2>
      <app-about-settings />
    </div>
  `,
  styles: [`.groups { max-width: 820px; }`],
})
export class SettingsComponent {
  private readonly list = toSignal(inject(SupportedVersionService).list().pipe(catchError(() => of([]))), { initialValue: [] });

  /** The series, the oldest first; "Open" when there are none or they could not be read. */
  protected readonly versions = computed(() =>
    [...this.list()].sort((a, b) => a.major - b.major || a.minor - b.minor).map(version => version.series).join(', ') || 'Open');
}
