// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ChangeDetectionStrategy, Component, computed, effect, input, signal } from '@angular/core';
import { RenderPicture } from '../../core/services/project-renders.service';

/** Somebody who walks along the strip does not have a large picture made of each one passed. */
const REST_MS = 200;
/** The manager makes one large picture at a time and turns others away meanwhile: asked again after these pauses. */
const PAUSES_MS = [3000, 6000, 12000];

/** A picture of a render: its small preview at once, and the larger one over it as soon as that is loaded. */
@Component({
  selector: 'app-large-picture',
  standalone: true,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (small() && small() !== broken()) {
      <img class="small" [src]="small()" [alt]="alt()" (error)="broken.set(small())">
    } @else if (!loaded()) {
      <ng-content />
    }
    @if (asked(); as address) {
      <img class="sharp" [class.loaded]="loaded()" [src]="address" alt="" (load)="loaded.set(true)" (error)="turnedAway()">
    }
  `,
  styles: [`
    img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: contain; }
    .sharp { visibility: hidden; }
    .sharp.loaded { visibility: visible; }
  `],
})
export class LargePictureComponent {
  readonly picture = input.required<RenderPicture>();
  readonly alt = input.required<string>();

  protected readonly small = computed(() => this.picture().thumbnail);
  protected readonly broken = signal<string | null>(null);
  /**
   * The large picture keeps its address when the frame is rendered again. The name of its file is added, so a
   * frame whose new file has another name is asked for again, and an unchanged one is not. A new file may also
   * get the old name: the browser then keeps the old large picture until the page is loaded again.
   */
  private readonly address = computed(() => {
    const { large, image, thumbnail } = this.picture();
    return large && `${large}?of=${encodeURIComponent(image ?? thumbnail ?? '')}`;
  });
  protected readonly asked = signal<string | null>(null);
  protected readonly loaded = signal(false);
  private refusals = 0;
  private timer?: ReturnType<typeof setTimeout>;

  constructor() {
    effect(onCleanup => {
      const address = this.address();
      this.refusals = 0;
      this.asked.set(null);
      this.loaded.set(false);
      if (address) this.askAfter(REST_MS, address);
      onCleanup(() => clearTimeout(this.timer));
    });
  }

  /** Stays on the small preview after the last pause. */
  protected turnedAway(): void {
    const address = this.asked();
    this.asked.set(null);
    this.loaded.set(false);
    const pause = PAUSES_MS[this.refusals++];
    if (address && pause) this.askAfter(pause, address);
  }

  private askAfter(pause: number, address: string): void {
    this.timer = setTimeout(() => this.asked.set(address), pause);
  }
}
