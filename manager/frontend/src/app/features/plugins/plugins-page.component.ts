// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component } from '@angular/core';
import { BlenderAddonSectionComponent } from './blender-addon-section.component';

/** `/plugins`: the editor plug-in downloads, one section per client. */
@Component({
  selector: 'app-plugins-page',
  standalone: true,
  imports: [BlenderAddonSectionComponent],
  template: `
    <h1>Plugins</h1>
    <app-blender-addon-section />
  `,
})
export class PluginsPageComponent {}
