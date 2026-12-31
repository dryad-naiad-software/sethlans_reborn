// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, Input } from '@angular/core';
import { formNotices } from './setup-errors';
import { SetupForm } from './setup.types';

/** What should be known before the first choice: how the last start ended, notices, files left over. */
@Component({
  selector: 'app-setup-intro',
  standalone: true,
  template: `
    @if (form.last_failure) {
      <!-- The full reason names what failed itself ("First start failed: ..."), #348. -->
      <p class="setup-error last-failure" role="alert">
        The last start ended with this error: {{ form.last_failure }}
      </p>
    }
    @for (line of notices(); track $index) {
      <p class="setup-warning">{{ line }}</p>
    }
    @if (form.leftovers.length) {
      <p class="setup-note">Files of an earlier setup are still here; they are not used:</p>
      <ul class="setup-note">
        @for (path of form.leftovers; track path) {
          <li class="setup-mono">{{ path }}</li>
        }
      </ul>
    }
  `,
})
export class SetupIntroComponent {
  @Input({ required: true }) form!: SetupForm;

  notices(): string[] {
    return formNotices(this.form.errors, this.form.mode);
  }
}
