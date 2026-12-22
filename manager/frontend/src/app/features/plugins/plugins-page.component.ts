// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, inject } from '@angular/core';
import { AuthService } from '../../core/services/auth.service';
import { BlenderAddonSectionComponent } from './blender-addon-section.component';
import { UnrealPluginSectionComponent } from './unreal-plugin-section.component';

/** `/plugins`: the editor plug-in downloads, one section per client. */
@Component({
  selector: 'app-plugins-page',
  standalone: true,
  imports: [BlenderAddonSectionComponent, UnrealPluginSectionComponent],
  template: `
    <h1>Plugins</h1>
    <app-blender-addon-section />
    @if (auth.canSendUnreal) {
      <app-unreal-plugin-section />
    } @else {
      <p class="unreal-off">Unreal is not turned on for your account; ask an administrator.</p>
    }
  `,
})
export class PluginsPageComponent {
  /** Read live: the Unreal section asks `unreal-plugin/` only with the Unreal tick (UR-WEB-6). */
  protected readonly auth = inject(AuthService);
}
