// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatDialog } from '@angular/material/dialog';
import { RenderPicture } from '../../core/services/project-renders.service';
import { shot, version } from '../projects/sequence.fixtures';
import { picture, render } from './project-page.fixtures';
import { RenderStageComponent } from './render-stage.component';

describe('The large picture and its strip (#869)', () => {
  let fixture: ComponentFixture<RenderStageComponent>;
  let page: HTMLElement;

  function show(frames: number[], overrides: Parameters<typeof render>[0] = {}): void {
    const newest = frames.at(-1);
    fixture.componentRef.setInput('render', render({ thumbnail: newest === undefined ? null : `/media/${newest}.png`, ...overrides }));
    fixture.componentRef.setInput('pictures', { total: 240, done: 200, pictures: frames.map(frame => picture(frame)) });
    fixture.detectChanges();
    TestBed.tick();
  }
  const label = (): string => page.querySelector('.label')!.textContent!.trim();
  const thumbs = (): HTMLButtonElement[] => Array.from(page.querySelectorAll('.thumb'));
  const names = (): string[] => thumbs().map(thumb => thumb.getAttribute('aria-label')!);
  function key(name: string): void {
    document.activeElement!.dispatchEvent(new KeyboardEvent('keydown', { key: name, bubbles: true }));
    fixture.detectChanges();
  }

  beforeEach(() => {
    fixture = TestBed.createComponent(RenderStageComponent);
    page = fixture.nativeElement;
    document.body.append(page);
  });

  it('shows the newest with its frame, and follows a newer one', () => {
    show([1, 50, 100]);
    expect(label()).toBe('Frame 100, the newest');
    expect(page.querySelectorAll('.empty').length).toBeGreaterThan(0);
    show([1, 50, 100, 120]);
    expect(label()).toBe('Frame 120, the newest');
  });

  it('a picture somebody chose stays through refreshes until the newest is chosen again', () => {
    show([1, 50, 100]);
    thumbs()[1].click();
    fixture.detectChanges();
    expect(label()).toBe('Frame 50');
    show([1, 40, 80, 120]);
    expect(label()).toBe('Frame 50');
    expect(names()).toContain('Frame 50');
    thumbs().at(-1)!.click();
    show([1, 40, 80, 130]);
    expect(label()).toBe('Frame 130, the newest');
  });

  it('a chosen frame that is rendered again shows its new picture', () => {
    show([1, 50, 100]);
    thumbs()[1].click();
    show([1, 50, 100]);
    fixture.componentRef.setInput('pictures', {
      total: 240, done: 200, pictures: [picture(1), picture(50, { thumbnail: '/media/50_again.png' }), picture(100)],
    });
    fixture.detectChanges();
    expect(page.querySelector('.large img')!.getAttribute('src')).toBe('/media/50_again.png');
  });

  it('#902: a picture that is gone leaves a sign in the strip, not a broken image', () => {
    show([1, 50, 100]);
    thumbs()[1].querySelector('img')!.dispatchEvent(new Event('error'));
    fixture.detectChanges();
    expect(thumbs().map(thumb => thumb.querySelector('img') !== null)).toEqual([true, false, true]);
    expect(thumbs()[1].querySelector('mat-icon')).not.toBeNull();
  });

  it('the arrow keys move along the strip and show each picture; only the shown one is a tab stop', () => {
    show([1, 50, 100]);
    thumbs()[2].focus();
    key('ArrowLeft');
    expect(label()).toBe('Frame 50');
    expect(document.activeElement).toBe(thumbs()[1]);
    expect(thumbs().map(thumb => thumb.tabIndex)).toEqual([-1, 0, -1]);
    key('Home');
    key('ArrowLeft');
    expect(label()).toBe('Frame 1');
    key('End');
    expect(label()).toBe('Frame 100, the newest');
  });

  it('new pictures do not take the focus from the strip', () => {
    show([1, 50, 100]);
    thumbs()[2].focus();
    show([1, 30, 60, 90, 120]);
    expect(document.activeElement?.getAttribute('aria-label')).toBe('Frame 100');
  });

  it('names the shot of a sequence', () => {
    fixture.componentRef.setInput('version', version({ shots: [
      shot({ name: 'sh010', start_frame: 0, end_frame: 50 }), shot({ name: 'sh020', start_frame: 50, end_frame: 99 }),
    ] }));
    show([49, 50], { kind: 'sequence', unit: 'shots' });
    expect(label()).toBe('Shot sh020, frame 50, the newest');
    expect(names()[0]).toBe('Shot sh010, frame 49');
  });

  it('opens the shown picture in full size', () => {
    const open = spyOn(TestBed.inject(MatDialog), 'open');
    show([1, 50]);
    page.querySelector<HTMLButtonElement>('.open')!.click();
    expect(open.calls.mostRecent().args[1]!.data).toEqual({ title: 'Final, frame 50', image: '/media/full/50.png', thumbnail: '/media/50.png' });
  });

  it('says so without a picture, and for a format without a preview', () => {
    show([]);
    expect(page.textContent).toContain('No picture yet');
    expect(page.querySelector('.strip')).toBeNull();
    const none: RenderPicture = picture(null, { thumbnail: null });
    fixture.componentRef.setInput('render', render({ kind: 'single', thumbnail: null }));
    fixture.componentRef.setInput('pictures', { total: 1, done: 1, pictures: [none] });
    fixture.detectChanges();
    expect(page.textContent).toContain('No preview of this format');
    expect(page.querySelector<HTMLButtonElement>('.open')!.disabled).toBeFalse();
    expect(page.querySelector('.strip')).toBeNull();
  });
});
