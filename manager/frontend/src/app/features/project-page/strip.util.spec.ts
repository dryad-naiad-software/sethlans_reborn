// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { RenderPictures } from '../../core/services/project-renders.service';
import { picture } from './project-page.fixtures';
import { newestOf, stripOf } from './strip.util';

function answer(frames: number[], total: number, done = frames.length): RenderPictures {
  return { total, done, pictures: frames.map(frame => picture(frame)) };
}
const framesOf = (strip: ReturnType<typeof stripOf>): (number | null)[] => strip.pictures.map(one => one.frame);

describe('The strip of finished pictures (#869)', () => {
  const all = answer([1, 15, 29, 43, 57, 71, 85, 99, 113, 127, 141, 154], 240, 154);

  it('fills as far as the render has come and shows the rest empty', () => {
    const strip = stripOf(all, [picture(154)], 12);
    expect(strip.pictures.length).toBe(8);
    expect(strip.empty).toBe(4);
    expect(framesOf(strip)[0]).toBe(1);
    expect(framesOf(strip).at(-1)).toBe(154);
  });

  it('a done render has no empty places, a render of few frames only so many places', () => {
    expect(stripOf(answer([1, 2, 3], 3), [picture(3)], 12)).toEqual(jasmine.objectContaining({ empty: 0 }));
    expect(stripOf(answer([1, 2], 5), [picture(2)], 12).empty).toBe(3);
    expect(stripOf({ ...all, done: 240 }, [picture(154)], 6).pictures.length).toBe(6);
  });

  it('nearly done still shows that something is to come', () => {
    expect(stripOf({ ...all, done: 239 }, [picture(154)], 12).empty).toBe(1);
  });

  it('keeps the newest and the chosen picture, in frame order, also when the answer no longer has it', () => {
    const strip = stripOf(all, [picture(127), picture(20), picture(15)], 6);
    expect(framesOf(strip)).toEqual(framesOf(strip).slice().sort((a, b) => a! - b!));
    for (const frame of [15, 20, 127]) expect(framesOf(strip)).toContain(frame);
    expect(strip.pictures.length + strip.empty).toBe(6);
  });

  it('a still image has no strip', () => {
    expect(stripOf(answer([1], 1), [picture(null)], 12)).toEqual({ pictures: [], empty: 0 });
  });

  it('the newest is the one the render shows, else the last frame', () => {
    expect(newestOf(all.pictures, '/media/43.png')?.frame).toBe(43);
    expect(newestOf(all.pictures, null)?.frame).toBe(154);
    expect(newestOf([], null)).toBeNull();
  });
});
