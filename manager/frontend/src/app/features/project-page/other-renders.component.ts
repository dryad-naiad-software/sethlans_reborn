// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import {
  ChangeDetectionStrategy, Component, ElementRef, Injector, afterNextRender, effect, inject, input, output, signal,
  viewChildren,
} from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { ProjectRender } from '../../core/services/project-renders.service';
import { renderKey } from './project-page.store';
import { RenderRowComponent } from './render-row.component';

/** The renders below the one on top, newest first. */
@Component({
  selector: 'app-other-renders',
  standalone: true,
  imports: [MatButtonModule, RenderRowComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <h2>Other renders</h2>
    <ul class="panel" role="list">
      @for (render of renders(); track keyOf(render)) {
        <li #row>
          <app-render-row [render]="render" [projectId]="projectId()" [projectPaused]="projectPaused()"
            (changed)="changed.emit()" (chosen)="chosen.emit($event)" />
        </li>
      }
    </ul>
    @if (hasMore() || awaited() >= 0) {
      <button mat-stroked-button type="button" class="show-more" (click)="showMore()">Show more</button>
    }
  `,
  styles: [`
    .panel > li:hover { background: color-mix(in srgb, var(--track) 35%, var(--card)); }
    .panel > li:first-child { border-radius: 7px 7px 0 0; }
    .panel > li:last-child { border-radius: 0 0 7px 7px; }
    .show-more { display: flex; margin: 16px auto 0; }
  `],
})
export class OtherRendersComponent {
  private readonly injector = inject(Injector);
  private readonly rows = viewChildren<ElementRef<HTMLElement>>('row');

  readonly renders = input.required<ProjectRender[]>();
  readonly projectId = input.required<string>();
  readonly projectPaused = input(false);
  readonly hasMore = input(false);

  readonly changed = output<void>();
  readonly chosen = output<MouseEvent>();
  readonly more = output<void>();
  protected readonly keyOf = renderKey;
  /** The place of the first row that "Show more" will bring, which then takes the focus; -1 for none. */
  protected readonly awaited = signal(-1);

  constructor() {
    effect(() => {
      const from = this.awaited();
      if (from < 0 || this.renders().length <= from) return;
      this.awaited.set(-1);
      afterNextRender(() => this.rows()[from]?.nativeElement.querySelector('a')?.focus(), { injector: this.injector });
    });
  }

  protected showMore(): void {
    this.awaited.set(this.renders().length);
    this.more.emit();
  }
}
