// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, input, output } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { FilesGroupComponent } from './files-group.component';
import { MachinesGroupComponent } from './machines-group.component';
import { QualityGroupComponent } from './quality-group.component';
import { RenderForm } from './render-form';
import { GROUP_TITLES, GroupId, Refusal, formMissingText, groupInvalid, groupText, startText } from './render-form.summary';
import { RenderWarningsComponent } from './render-warnings.component';
import { WhatGroupComponent } from './what-group.component';

type Folded = 'quality' | 'files' | 'machines';

/** Every setting on one page: what to render open, the other groups folded to a line with their values. */
@Component({
  selector: 'app-advanced-view',
  standalone: true,
  imports: [
    MatButtonModule, FilesGroupComponent, MachinesGroupComponent, QualityGroupComponent, RenderWarningsComponent,
    WhatGroupComponent,
  ],
  templateUrl: './advanced-view.component.html',
})
export class AdvancedViewComponent {
  readonly model = input.required<RenderForm>();
  readonly showName = input(true);
  readonly refusal = input<Refusal | null>(null);
  readonly submitting = input(false);
  /** A group to open from outside. */
  readonly openGroup = input<GroupId | null>(null);
  readonly openAll = input(false);
  readonly start = output<void>();
  readonly cancelled = output<void>();

  readonly folded: readonly Folded[] = ['quality', 'files', 'machines'];
  readonly titles = GROUP_TITLES;
  private readonly opened = new Set<Folded>();

  /** Once open, a group stays open: it must not fold away while a mistake in it is being put right. */
  isOpen(group: Folded): boolean {
    if (groupInvalid(this.model(), group) || this.refusal()?.group === group || this.openGroup() === group) {
      this.opened.add(group);
    }
    return this.openAll() || this.opened.has(group);
  }

  open(group: Folded): void { this.opened.add(group); }

  text(group: Folded): string { return groupText(this.model(), group); }

  get startText(): string { return startText(this.model()); }
  get needs(): string { return formMissingText(this.model()); }
}
