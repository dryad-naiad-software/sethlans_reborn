// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ChangeDetectorRef, Component, ElementRef, Input, OnDestroy, OnInit, inject, viewChild } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatDialog } from '@angular/material/dialog';
import { MatIconModule } from '@angular/material/icon';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatSnackBar } from '@angular/material/snack-bar';
import { MatTooltipModule } from '@angular/material/tooltip';
import { Observable, Subscription, filter, takeWhile } from 'rxjs';
import {
  Animation, AnimationService, AnimationVideo, animationVideoErrorText,
} from '../../core/services/animation.service';
import { FFmpegStatusService } from '../../core/services/ffmpeg-status.service';
import { focusKeeper } from '../../shared/keep-focus.util';
import { ConfirmDialogComponent } from '../../shared/confirm-dialog.component';
import { AnimationVideoPlayerComponent } from './animation-video-player.component';
import {
  AnimationVideoForm, animationVideoForm, listedFramerate, videoSettingsFromForm,
} from './animation-video-form.util';
import { ITEM_TEXTS } from '../project-page/render-text.util';
import { VideoOutputSectionComponent } from './video-output-section.component';
import { HDR_FORMATS, framerateText, sameFramerate } from './render-payload.util';

const ERROR_CHARS = 200;

function building(videos: AnimationVideo[]): boolean {
  return videos.some(v => v.status === 'PENDING' || v.status === 'ASSEMBLING');
}

/**
 * VO-VID-11: the videos of one animation, one line each, with Play and
 * Download (DONE), a spinner (ASSEMBLING), the error and Retry (ERROR),
 * Delete (not ASSEMBLING), and "Make another video" once the animation is DONE.
 * The list starts from the animation's `videos` and is polled while one builds.
 */
@Component({
  selector: 'app-animation-videos',
  standalone: true,
  imports: [
    MatButtonModule, MatIconModule, MatProgressSpinnerModule, MatTooltipModule,
    AnimationVideoPlayerComponent, VideoOutputSectionComponent,
  ],
  template: `
    <div class="videos"><h3 #heading tabindex="-1">Videos</h3>
      @for (v of videos; track v.id) {
        <div class="video-line" tabindex="-1">
          <span class="video-text">{{ v.settings.container }} ({{ v.settings.codec }}) {{ rateText(v) }} fps</span>
          <span class="video-status">{{ statusText(v) }}</span>
          @switch (v.status) {
            @case ('DONE') {
              <button mat-stroked-button class="play-video" (click)="togglePlay(v)">
                <mat-icon>{{ playingId === v.id ? 'stop' : 'play_arrow' }}</mat-icon> {{ playingId === v.id ? 'Close' : 'Play' }}
              </button>
              @if (v.download_url) {
                <a mat-stroked-button class="download-video" [href]="v.download_url" download><mat-icon>movie</mat-icon> Download</a>
              }
            }
            @case ('ASSEMBLING') { <mat-spinner class="video-spinner" diameter="20" /> }
            @case ('ERROR') {
              <span class="video-error" [matTooltip]="v.error" matTooltipTouchGestures="off">{{ shortError(v.error) }}</span>
              <button mat-stroked-button color="warn" class="retry-video" [attr.aria-disabled]="retrying.has(v.id)" (click)="retry(v)"><mat-icon>replay</mat-icon> Retry</button>
            }
          }
          @if (v.status !== 'ASSEMBLING') {
            <button mat-button class="delete-video" (click)="remove(v)"><mat-icon>delete</mat-icon> Delete</button>
          }
        </div>
        @if (playingId === v.id && v.status === 'DONE') { <app-animation-video-player [video]="v" /> }
      } @empty { <p class="no-videos">No videos yet.</p> }
      @if (animation.status === 'DONE') {
        @if (form) {
          <div class="make-form" tabindex="-1" role="group" aria-label="New video">
            <app-video-output-section [parentForm]="form" [outputFormat]="outputFormat"
              [assemblyReady]="ffmpeg.videoAssemblyReady()" [assemblyLoading]="ffmpeg.loading()" />
            @if (rateHint) { <p class="rate-hint">{{ rateHint }}</p> }
            <button mat-raised-button color="primary" class="create-video" [disabled]="!creating && !canCreate" [attr.aria-disabled]="creating" (click)="create()">Create</button>
            <button mat-button class="cancel-video" (click)="closeForm()">Cancel</button>
          </div>
        } @else {
          <button mat-stroked-button class="make-video" (click)="openForm()"><mat-icon>add</mat-icon> Make another video</button>
        }
      }
    </div>
  `,
  styles: [`
    .videos { margin: 12px 0; } .videos h3 { margin: 0 0 8px; font-size: 15px; } .videos h3:focus { outline: none; }
    [aria-disabled='true'] { opacity: .5; }
    .video-line { display: flex; gap: 12px; align-items: center; flex-wrap: wrap; padding: 4px 0; }
    .video-status { font-size: 13px; color: var(--dim); }
    .video-error { font-size: 13px; color: var(--bad); word-break: break-word; flex-basis: 100%; }
    .no-videos, .rate-hint { color: var(--dim); font-size: 14px; } .make-form { margin-top: 8px; }
  `],
})
export class AnimationVideosComponent implements OnInit, OnDestroy {
  private readonly animationService = inject(AnimationService);
  private readonly snackBar = inject(MatSnackBar);
  private readonly dialog = inject(MatDialog);
  readonly ffmpeg = inject(FFmpegStatusService);
  private readonly changes = inject(ChangeDetectorRef);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;
  private readonly heading = viewChild.required<ElementRef<HTMLElement>>('heading');
  /** Where the focus goes when the button that had it has gone with a new answer. */
  private next: () => HTMLElement | null | undefined = () => null;
  private readonly keepFocus = focusKeeper(this.heading, () => this.next() ?? undefined);
  private sub?: Subscription;
  /** Asks whether videos can be made, while the form is open. */
  private readiness?: Subscription;
  private readonly actions = new Subscription();

  @Input({ required: true }) animation!: Animation;

  videos: AnimationVideo[] = [];
  playingId: number | null = null;
  form: AnimationVideoForm | null = null;
  /** Set when the last video's rate is not in the list and another was chosen. */
  rateHint: string | null = null;
  creating = false;
  readonly retrying = new Set<number>();

  get outputFormat(): string {
    const fmt = this.animation.render_settings?.['render.image_settings.file_format'];
    return typeof fmt === 'string' ? fmt : 'PNG';
  }

  /**
   * Gated on the same signals the section's effect uses, never on the
   * control's disabled state, which that effect sets after this binding is checked.
   */
  get canCreate(): boolean {
    return !!this.form && !this.creating && this.ffmpeg.videoAssemblyReady()
      && !HDR_FORMATS.has(this.outputFormat) && !!this.form.controls.generateVideo.value && this.form.valid;
  }

  ngOnInit(): void {
    this.videos = this.animation.videos ?? [];
    this.refresh();
  }

  ngOnDestroy(): void {
    this.sub?.unsubscribe();
    this.actions.unsubscribe();
  }

  /** Fetch now, then poll while a video is PENDING or ASSEMBLING. */
  refresh(): void {
    this.sub?.unsubscribe();
    this.sub = this.animationService.pollVideos(this.animation.id).pipe(
      takeWhile(building, true),
    ).subscribe({ next: videos => this.show(videos), error: () => undefined });
  }

  statusText(v: AnimationVideo): string { return ITEM_TEXTS[v.status]; }

  rateText(v: AnimationVideo): string { return framerateText(v.settings?.framerate); }

  shortError(error: string): string {
    return error.length > ERROR_CHARS ? `${error.substring(0, ERROR_CHARS)}...` : error;
  }

  togglePlay(v: AnimationVideo): void { this.playingId = this.playingId === v.id ? null : v.id; }

  openForm(): void {
    // The form itself: its first field cannot take the focus until FFmpeg is known to be ready.
    this.next = () => this.host.querySelector<HTMLElement>('.make-form');
    this.keepFocus();
    this.readiness?.unsubscribe();
    this.readiness = this.ffmpeg.untilReady().subscribe({ error: () => undefined });
    this.actions.add(this.readiness);
    const source = this.videos.at(-1)?.settings;
    this.form = animationVideoForm(source);
    const chosen = listedFramerate(source?.framerate);
    this.rateHint = source?.framerate != null && !sameFramerate(chosen, source.framerate)
      ? `The last video's ${framerateText(source.framerate)} fps is not in the list; ${framerateText(chosen)} is chosen.`
      : null;
  }

  closeForm(): void {
    this.next = () => this.host.querySelector<HTMLElement>('.make-video');
    this.keepFocus();
    this.readiness?.unsubscribe();
    this.form = null;
  }

  create(): void {
    if (!this.form || !this.canCreate) return;
    this.creating = true;
    const settings = videoSettingsFromForm(this.form);
    this.act(this.animationService.createVideo(this.animation.id, settings), 'Video build started', () => this.closeForm(), () => { this.creating = false; });
  }

  retry(v: AnimationVideo): void {
    if (this.retrying.has(v.id)) return;
    this.retrying.add(v.id);
    this.act(this.animationService.retryVideo(v.id), 'Video build restarted', undefined,
      () => this.retrying.delete(v.id));
  }

  remove(v: AnimationVideo): void {
    const data = {
      title: 'Delete video', confirmText: 'Delete',
      message: `Delete the ${v.settings.container} video (${this.rateText(v)} fps)?`,
    };
    this.actions.add(this.dialog.open(ConfirmDialogComponent, { data }).afterClosed()
      .pipe(filter((ok: boolean) => ok === true))
      .subscribe(() => this.act(this.animationService.deleteVideo(v.id), 'Video deleted', () => {
        if (this.playingId === v.id) this.playingId = null;
      })));
  }

  private act(call: Observable<unknown>, done: string, after?: () => void, always?: () => void): void {
    this.actions.add(call.subscribe({
      next: () => {
        always?.();
        after?.();
        this.snackBar.open(done, 'Dismiss', { duration: 3000 });
        this.refresh();
      },
      error: (error: unknown) => {
        always?.();
        this.changes.markForCheck();
        this.snackBar.open(animationVideoErrorText(error, 'The video request failed'), 'Dismiss', { duration: 5000 });
      },
    }));
  }

  private show(videos: AnimationVideo[]): void {
    // The line at the same place: the video that is built again, or the one after a deleted one.
    const lines = (): HTMLElement[] => Array.from(this.host.querySelectorAll<HTMLElement>('.video-line'));
    const at = lines().findIndex(line => line.contains(document.activeElement));
    if (at >= 0) this.next = () => lines()[at] ?? lines().at(-1);
    this.keepFocus();
    this.videos = videos;
    this.changes.markForCheck(); // the page around it is only checked when its own data change
    if (this.playingId !== null && !videos.some(v => v.id === this.playingId && v.status === 'DONE')) {
      this.playingId = null;
    }
  }
}
