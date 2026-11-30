// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { FormControl, FormGroup, Validators } from '@angular/forms';
import { VideoFramerate, VideoSettings } from '../../core/services/animation.service';
import { VIDEO_FRAMERATES, VIDEO_PRESETS, sameFramerate } from './render-payload.util';

/** The form "Make another video" hands to `VideoOutputSectionComponent`. */
export type AnimationVideoForm = FormGroup<{
  generateVideo: FormControl<boolean>;
  videoPreset: FormControl<string>;
  videoFramerate: FormControl<VideoFramerate>;
  videoContainer: FormControl<string>;
  videoCodec: FormControl<string>;
  videoCrf: FormControl<number>;
}>;

const DEFAULT_FRAMERATE: VideoFramerate = 24;

function fps(rate: VideoFramerate): number {
  return typeof rate === 'number' ? rate : rate[0] / rate[1];
}

function isFramerate(rate: unknown): rate is VideoFramerate {
  if (typeof rate === 'number') return Number.isFinite(rate) && rate > 0;
  return Array.isArray(rate) && rate.length === 2
    && rate.every(n => typeof n === 'number' && Number.isFinite(n) && n > 0);
}

/**
 * A rate the frame-rate select lists, so a prefilled select is never blank:
 * the listed entry equal to `rate`, else the listed rate nearest to it,
 * else the default 24 (no usable rate).
 */
export function listedFramerate(rate: unknown): VideoFramerate {
  if (!isFramerate(rate)) return DEFAULT_FRAMERATE;
  const exact = VIDEO_FRAMERATES.find(r => sameFramerate(r.value, rate));
  if (exact) return exact.value;
  const target = fps(rate);
  return VIDEO_FRAMERATES.reduce((best, r) =>
    Math.abs(fps(r.value) - target) < Math.abs(fps(best.value) - target) ? r : best,
  ).value;
}

/** A new form, prefilled from an existing video's settings when given. */
export function animationVideoForm(source?: VideoSettings | null): AnimationVideoForm {
  const known = !!source && (source.preset in VIDEO_PRESETS || source.preset === 'custom');
  const preset = source ? (known ? source.preset : 'custom') : 'web_h264';
  const base = VIDEO_PRESETS[preset] ?? VIDEO_PRESETS['web_h264'];
  return new FormGroup({
    generateVideo: new FormControl(true, { nonNullable: true }),
    videoPreset: new FormControl(preset, { nonNullable: true }),
    videoFramerate: new FormControl<VideoFramerate>(
      listedFramerate(source?.framerate), { nonNullable: true }),
    videoContainer: new FormControl(source?.container ?? base.container, { nonNullable: true }),
    videoCodec: new FormControl(source?.codec ?? base.codec, { nonNullable: true }),
    videoCrf: new FormControl(source?.crf ?? base.crf, {
      nonNullable: true, validators: [Validators.min(0), Validators.max(51)],
    }),
  });
}

/** The `video_settings` body, the same five keys the create form sends. */
export function videoSettingsFromForm(form: AnimationVideoForm): VideoSettings {
  const v = form.getRawValue();
  return {
    preset: v.videoPreset, container: v.videoContainer, codec: v.videoCodec,
    framerate: v.videoFramerate, crf: v.videoCrf,
  };
}
