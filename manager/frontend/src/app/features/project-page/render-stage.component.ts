// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import {
  ChangeDetectionStrategy, Component, ElementRef, Injector, afterNextRender, computed, effect, inject, input, signal, untracked,
  viewChildren,
} from '@angular/core';
import { MatDialog } from '@angular/material/dialog';
import { MatIconModule } from '@angular/material/icon';
import { ProjectRender, RenderPicture, RenderPictures } from '../../core/services/project-renders.service';
import { SequenceSubmission } from '../../core/services/sequence.types';
import { ViewportService } from '../../core/services/viewport.service';
import { LargePictureComponent } from './large-picture.component';
import { PictureDialogComponent, PictureDialogData } from './picture-dialog.component';
import { STRIP_PLACES, STRIP_PLACES_PHONE, newestOf, samePicture, stripOf } from './strip.util';

const STEP: Record<string, number> = { ArrowLeft: -1, ArrowRight: 1, Home: -Infinity, End: Infinity };

/**
 * The large picture of a render and, below it, a few of its finished ones. It shows the newest until somebody
 * picks another, which then stays through every refresh.
 */
@Component({
  selector: 'app-render-stage',
  standalone: true,
  imports: [LargePictureComponent, MatIconModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="large">
      @if (shown(); as picture) {
        <button type="button" class="open" [disabled]="!picture.image" [attr.aria-label]="'Open ' + label(picture) + ' in full size'"
                (click)="open(picture)">
          <app-large-picture [picture]="picture" [alt]="label(picture)">
            <span class="none"><mat-icon aria-hidden="true">image</mat-icon> No preview of this format</span>
          </app-large-picture>
        </button>
        <span class="label" aria-hidden="true">{{ label(picture) }}</span>
      } @else {
        <span class="none"><mat-icon aria-hidden="true">{{ moving() ? 'movie' : 'image' }}</mat-icon> {{ over() ? 'No picture' : 'No picture yet' }}</span>
      }
    </div>
    @if (strip().pictures.length) {
      <div class="strip" role="group" aria-label="Finished pictures" [style.--places]="strip().pictures.length + strip().empty"
           (keydown)="move($event)">
        @for (picture of strip().pictures; track picture.frame) {
          <button #thumb type="button" class="thumb" [attr.aria-pressed]="isShown(picture)" [attr.aria-label]="label(picture)"
                  [attr.tabindex]="isShown(picture) ? 0 : -1" (click)="choose(picture)" (focus)="focused.set(picture)"
                  (blur)="left()">
            @if (picture.thumbnail && !broken().has(picture.thumbnail)) {
              <img [src]="picture.thumbnail" alt="" loading="lazy" decoding="async" (error)="lost(picture.thumbnail)">
            } @else { <mat-icon aria-hidden="true">image</mat-icon> }
          </button>
        }
        @for (place of empties(); track $index) { <span class="empty"></span> }
      </div>
    }
  `,
  styles: [`
    /* Dark in both themes, as pictures are judged against black. */
    :host { display: flex; flex-direction: column; min-width: 0; color-scheme: dark; background: var(--bar); color: var(--ink); }
    .large { position: relative; display: flex; flex: 1; min-height: 330px; }
    .open { flex: 1; width: 100%; padding: 0; border: 0; background: none; color: inherit; font: inherit; cursor: zoom-in; }
    .open:disabled { cursor: default; }
    .open:focus-visible { outline-offset: -4px; }
    .none {
      display: flex; flex: 1; flex-direction: column; align-items: center; justify-content: center; gap: 8px;
      height: 100%; color: var(--dim);
    }
    .none mat-icon { width: 40px; height: 40px; font-size: 40px; }
    .label {
      position: absolute; bottom: 12px; left: 14px; padding: 4px 10px; border-radius: 5px; font-size: 13px; font-weight: 600;
      background: color-mix(in srgb, var(--bar) 80%, transparent); pointer-events: none;
    }
    .strip { display: grid; grid-template-columns: repeat(var(--places), minmax(0, 1fr)); gap: 4px; padding: 8px; }
    .thumb, .empty { height: 44px; border-radius: 3px; background: var(--card); }
    .thumb { padding: 0; border: 0; overflow: hidden; cursor: pointer; }
    .thumb { color: var(--dim); }
    .thumb mat-icon { display: block; margin: auto; }
    .thumb img { display: block; width: 100%; height: 100%; object-fit: cover; opacity: .75; }
    .thumb[aria-pressed='true'] { box-shadow: 0 0 0 2px var(--ink); }
    .thumb[aria-pressed='true'] img, .thumb:hover img { opacity: 1; }
    .thumb:focus-visible { outline-offset: 3px; }
    @media (max-width: 599.98px) { .large { flex: none; min-height: 0; aspect-ratio: 16 / 9; } }
    @media (forced-colors: active) { .thumb[aria-pressed='true'] { outline: 2px solid Highlight; } }
  `],
})
export class RenderStageComponent {
  private readonly dialog = inject(MatDialog);
  private readonly injector = inject(Injector);
  private readonly viewport = inject(ViewportService);
  private readonly thumbs = viewChildren<ElementRef<HTMLButtonElement>>('thumb');

  readonly render = input.required<ProjectRender>();
  /** Null until they are known; the preview of the render itself is shown until then. */
  readonly pictures = input<RenderPictures | null>(null);
  /** Of a sequence: says which shot a frame belongs to. */
  readonly version = input<SequenceSubmission | null>(null);

  private readonly chosen = signal<RenderPicture | null>(null);
  protected readonly focused = signal<RenderPicture | null>(null);
  /** The addresses that could not be loaded; a picture made again has another one. */
  protected readonly broken = signal<ReadonlySet<string>>(new Set());
  private renewing = false;

  protected readonly moving = computed(() => ['animation', 'sequence'].includes(this.render().kind));
  protected readonly over = computed(() => ['failed', 'canceled', 'done'].includes(this.render().state));
  private readonly newest = computed<RenderPicture | null>(() => {
    const { thumbnail } = this.render();
    const known = newestOf(this.pictures()?.pictures ?? [], thumbnail);
    return known ?? (thumbnail ? { frame: null, thumbnail, image: null, large: null } : null);
  });
  /** The chosen one as the last answer has it: the frame may have been rendered again. */
  protected readonly shown = computed(() => {
    const chosen = this.chosen();
    if (!chosen) return this.newest();
    return this.pictures()?.pictures.find(picture => samePicture(picture, chosen)) ?? chosen;
  });
  protected readonly strip = computed(() => {
    const answer = this.pictures();
    // The focused one stays too, else a refresh would take the focus away.
    const kept = [this.newest(), this.chosen(), this.focused()].filter(one => one !== null);
    const places = this.viewport.phone() ? STRIP_PLACES_PHONE : STRIP_PLACES;
    return answer?.pictures.length ? stripOf(answer, kept, places) : { pictures: [], empty: 0 };
  });
  protected readonly empties = computed(() => Array.from({ length: this.strip().empty }));

  constructor() {
    // New pictures move the others along, and a button that is moved loses the focus.
    effect(() => {
      const { pictures } = this.strip();
      const held = untracked(this.focused);
      if (!held) return;
      this.renewing = true;
      afterNextRender(() => {
        this.renewing = false;
        if (document.activeElement !== document.body) return;
        const at = pictures.findIndex(picture => samePicture(picture, held));
        this.thumbs()[at]?.nativeElement.focus({ preventScroll: true });
      }, { injector: this.injector });
    });
  }

  /** "Frame 154, the newest"; "Shot sh020, frame 96"; a still image only says what it is. */
  protected label(picture: RenderPicture): string {
    if (picture.frame === null) return this.moving() ? 'The newest picture' : 'The picture';
    const { frame } = picture;
    const shot = this.version()?.shots?.find(one => frame >= one.start_frame && frame < one.end_frame);
    const name = shot ? `Shot ${shot.name}, frame ${frame}` : `Frame ${frame}`;
    return samePicture(picture, this.newest()) ? `${name}, the newest` : name;
  }

  protected lost(address: string): void { this.broken.update(known => new Set(known).add(address)); }

  /** Not when the button is only moved by new pictures. */
  protected left(): void { if (!this.renewing) this.focused.set(null); }

  protected isShown(picture: RenderPicture): boolean { return samePicture(picture, this.shown()); }

  protected choose(picture: RenderPicture): void {
    this.chosen.set(samePicture(picture, this.newest()) ? null : picture);
  }

  /** The arrow keys show the picture they reach. */
  protected move(event: KeyboardEvent): void {
    const step = STEP[event.key];
    const { pictures } = this.strip();
    const at = pictures.findIndex(picture => this.isShown(picture));
    if (step === undefined || at < 0) return;
    event.preventDefault();
    const next = Math.min(pictures.length - 1, Math.max(0, at + step));
    this.thumbs()[next].nativeElement.focus();
    this.choose(pictures[next]);
  }

  protected open(picture: RenderPicture): void {
    if (!picture.image) return;
    const title = picture.frame === null ? this.render().name
      : `${this.render().name}, ${this.label(picture).replace(', the newest', '').replace(/^F/, 'f')}`;
    const data: PictureDialogData = { title, image: picture.image, thumbnail: picture.thumbnail };
    this.dialog.open(PictureDialogComponent, { data, maxWidth: '95vw' });
  }
}
