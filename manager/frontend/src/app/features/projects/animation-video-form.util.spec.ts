// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { animationVideoForm, listedFramerate, videoSettingsFromForm } from './animation-video-form.util';
import { VIDEO_FRAMERATES } from './render-payload.util';

describe('animation video form', () => {
  it('a listed rate maps to the list entry itself, so the select shows it', () => {
    const ntsc = VIDEO_FRAMERATES.find(r => r.label === '29.97')!.value;
    expect(listedFramerate([30000, 1001])).toBe(ntsc);
    expect(listedFramerate(25)).toBe(25);
  });

  it('a rate the list lacks becomes the nearest listed rate; no usable rate is 24', () => {
    expect(listedFramerate(37)).toBe(30);
    expect(listedFramerate(100)).toBe(120);
    expect(listedFramerate([25000, 1001])).toBe(25);
    for (const bad of [null, undefined, 'x', 0, [1], [24, 0]]) expect(listedFramerate(bad)).toBe(24);
  });

  it('prefills from a video\'s settings and sends the same five keys', () => {
    const form = animationVideoForm({
      preset: 'custom', container: 'webm', codec: 'libvpx-vp9', crf: 30, framerate: [60000, 1001],
    });
    expect(videoSettingsFromForm(form)).toEqual({
      preset: 'custom', container: 'webm', codec: 'libvpx-vp9', crf: 30, framerate: [60000, 1001],
    });
  });

  it('starts from Web H.264 at 24 with no video; an unknown preset becomes custom', () => {
    expect(videoSettingsFromForm(animationVideoForm())).toEqual({
      preset: 'web_h264', container: 'mp4', codec: 'libx264', crf: 23, framerate: 24,
    });
    const form = animationVideoForm({ preset: 'gone', container: 'mov', codec: 'prores_ks', crf: 0, framerate: 24 });
    expect(form.controls.videoPreset.value).toBe('custom');
  });
});
