// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed, fakeAsync, tick } from '@angular/core/testing';
import { RenderPicture } from '../../core/services/project-renders.service';
import { LargePictureComponent } from './large-picture.component';
import { picture } from './project-page.fixtures';

describe('The large picture of a render (#869)', () => {
  let fixture: ComponentFixture<LargePictureComponent>;
  const LARGE = '/api/large/1/';

  function show(overrides: Partial<RenderPicture> = {}): void {
    fixture.componentRef.setInput('picture', picture(1, { large: LARGE, ...overrides }));
    fixture.componentRef.setInput('alt', 'Frame 1');
    fixture.detectChanges();
  }
  function wait(ms: number): void {
    tick(ms);
    fixture.detectChanges();
  }
  const sharp = (): HTMLImageElement | null => fixture.nativeElement.querySelector('.sharp');
  const small = (): HTMLImageElement | null => fixture.nativeElement.querySelector('.small');
  function answer(event: 'load' | 'error'): void {
    sharp()!.dispatchEvent(new Event(event));
    fixture.detectChanges();
  }
  /** Real images would answer by themselves. */
  beforeEach(() => {
    spyOnProperty(HTMLImageElement.prototype, 'src', 'set').and.callFake(function (this: HTMLImageElement, url: string) {
      this.dataset['src'] = url;
    });
    fixture = TestBed.createComponent(LargePictureComponent);
  });

  it('shows the small one at once and the large one over it when that is loaded', fakeAsync(() => {
    show();
    expect(small()!.dataset['src']).toBe('/media/1.png');
    wait(200);
    expect(sharp()!.dataset['src']).toContain(LARGE);
    expect(sharp()!.classList).not.toContain('loaded');
    answer('load');
    expect(sharp()!.classList).toContain('loaded');
  }));

  it('turned away, it asks three more times with longer pauses, then stays with the small one', fakeAsync(() => {
    show();
    wait(200);
    for (const pause of [3000, 6000, 12000]) {
      answer('error');
      expect(sharp()).toBeNull();
      wait(pause - 1);
      expect(sharp()).toBeNull();
      wait(1);
      expect(sharp()).not.toBeNull();
    }
    answer('error');
    wait(600_000);
    expect(sharp()).toBeNull();
    expect(small()).not.toBeNull();
  }));

  it('asks again when the frame was rendered again, not at a refresh that changes nothing', fakeAsync(() => {
    show();
    wait(200);
    answer('load');
    const first = sharp();
    show();
    wait(200);
    expect(sharp()).toBe(first);
    show({ image: '/media/full/1_b.png' });
    expect(sharp()).toBeNull();
    wait(200);
    expect(sharp()!.dataset['src']).not.toBe(first!.dataset['src']);
  }));

  it('does not ask for pictures somebody only passes, nor where there is no large one', fakeAsync(() => {
    show();
    wait(100);
    show({ large: null });
    wait(20_000);
    expect(sharp()).toBeNull();
  }));
});
