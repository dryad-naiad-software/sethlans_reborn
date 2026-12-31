// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ChangeDetectionStrategy, Component, computed, input, signal } from '@angular/core';
import { MatIconModule } from '@angular/material/icon';
import { CurrentRender } from '../../core/services/project.service';

/** The newest picture of a render, cut to fill 16:9, or a quiet stand-in when it has none. */
@Component({
  selector: 'app-project-picture',
  standalone: true,
  imports: [MatIconModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (address(); as src) {
      <img [src]="src" [alt]="alt() ?? 'Newest picture of ' + name()" loading="lazy" decoding="async"
           (error)="broken.set(src)">
    } @else {
      <mat-icon aria-hidden="true">{{ icon() }}</mat-icon>
    }
  `,
  styles: [`
    :host {
      display: flex; align-items: center; justify-content: center; aspect-ratio: 16 / 9; overflow: hidden;
      background: linear-gradient(160deg, var(--track), color-mix(in srgb, var(--track) 55%, var(--dim)));
    }
    img { display: block; width: 100%; height: 100%; object-fit: cover; }
    mat-icon { width: 40px; height: 40px; font-size: 40px; color: var(--card); }
  `],
})
export class ProjectPictureComponent {
  readonly render = input.required<Pick<CurrentRender, 'kind' | 'thumbnail'> | null | undefined>();
  /** Whose picture it is, for people who cannot see it. */
  readonly name = input.required<string>();
  /** Instead of "Newest picture of" its name, where it is another one. */
  readonly alt = input<string>();
  /** The address that could not be loaded; a newer picture has another one. */
  protected readonly broken = signal<string | null>(null);

  protected readonly address = computed(() => {
    const src = this.render()?.thumbnail ?? null;
    return src === this.broken() ? null : src;
  });
  protected readonly icon = computed(() => {
    const kind = this.render()?.kind;
    return kind === 'animation' || kind === 'sequence' ? 'movie' : 'image';
  });
}
