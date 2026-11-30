// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, Input } from '@angular/core';
import { AnimationVideo } from '../../core/services/animation.service';
import { CONTAINER_CONTENT_TYPES } from './render-payload.util';

/**
 * Plays one DONE animation video from its media URL (`file`), where the
 * browser's range requests work; the download is a separate link (VO-VID-11).
 */
@Component({
  selector: 'app-animation-video-player',
  standalone: true,
  template: `
    @if (video.file) {
      <div class="video-container">
        <video controls preload="metadata" class="video-player">
          <source [src]="video.file" [type]="videoMimeType" />
          Your browser does not support the video tag.
        </video>
      </div>
    }
  `,
  styles: [`
    .video-container { text-align: center; margin: 8px 0 12px; }
    .video-player { max-width: 100%; max-height: 60vh; border-radius: 4px; }
  `],
})
export class AnimationVideoPlayerComponent {
  @Input({ required: true }) video!: AnimationVideo;

  get videoMimeType(): string {
    return CONTAINER_CONTENT_TYPES[this.video.settings?.container] ?? 'video/mp4';
  }
}
