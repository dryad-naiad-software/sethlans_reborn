// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ChangeDetectionStrategy, Component, computed, input, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { ProgressBarComponent } from '../../shared/progress-bar.component';
import { DeviceRow } from './machine-devices.util';

/** One graphics card, or the processor, of a machine: the newest picture of what it renders, and how far it is. */
@Component({
  selector: 'app-device-row',
  standalone: true,
  imports: [RouterLink, ProgressBarComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="picture">
      @if (picture(); as src) { <img [src]="src" alt="" loading="lazy" decoding="async" (error)="broken.set(src)"> }
    </div>
    <div class="name">{{ row().name }}</div>
    <div class="text" [style.color]="'var(--' + row().tone + ')'">
      @if (row().job; as job) {
        <a [routerLink]="['/projects', job.project_id]">{{ row().text }}</a>
      } @else { {{ row().text }} }
    </div>
    <div class="progress" [title]="spoken()">
      @if (percent() !== null) {
        <app-progress-bar [percent]="percent()!" tone="run" [name]="row().text" [spoken]="spoken()" />
        <!-- Where nothing can be hovered over; the bar says it to a screen reader. -->
        <span class="spoken" aria-hidden="true">{{ spoken() }}</span>
      }
    </div>
  `,
  styles: [`
    :host {
      display: grid; grid-template-columns: 62px minmax(0, 1fr) minmax(0, 1fr) 120px; align-items: center; column-gap: 14px;
      min-height: 35px;
    }
    .picture { height: 35px; border-radius: 4px; background: var(--track); overflow: hidden; }
    img { display: block; width: 100%; height: 100%; object-fit: cover; }
    .name { font-weight: 600; overflow-wrap: anywhere; }
    .text { overflow-wrap: anywhere; }
    a { color: inherit; text-decoration: none; }
    a:hover { text-decoration: underline; }
    .spoken { display: none; color: var(--dim); font-size: 13px; }
    @media (hover: none) { .spoken { display: block; } }
    @container machines (max-width: 860px) {
      :host { grid-template-columns: 62px minmax(0, 1fr); row-gap: 2px; }
      .picture { grid-row: 1 / span 2; }
      .name, .text { grid-column: 2; }
      .progress { grid-column: 1 / -1; }
      app-progress-bar { margin-top: 6px; }
      .spoken { display: block; }
    }
  `],
})
export class DeviceRowComponent {
  readonly row = input.required<DeviceRow>();
  /** The address that could not be loaded; a newer picture has another one. */
  protected readonly broken = signal<string | null>(null);

  protected readonly picture = computed(() => {
    const job = this.row().job;
    const src = job?.is_render ? job.thumbnail ?? null : null;
    return src === this.broken() ? null : src;
  });
  protected readonly percent = computed(() => this.row().job?.estimated_percent ?? null);
  protected readonly spoken = computed(() => this.percent() === null ? '' : `estimated ${this.percent()}%`);
}
