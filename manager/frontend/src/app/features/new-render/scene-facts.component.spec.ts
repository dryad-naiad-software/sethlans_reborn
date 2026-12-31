// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { TestBed } from '@angular/core/testing';
import { s45SceneInfo } from '../../core/services/scene-info.fixtures';
import { SceneFactsComponent } from './scene-facts.component';

describe('A read scene, briefly (#871)', () => {
  it('says what matters in one line, folds the values and keeps every warning in sight', () => {
    const fixture = TestBed.createComponent(SceneFactsComponent);
    fixture.componentRef.setInput('info', s45SceneInfo({
      warnings: ['The compositor is used.'], missing_more: 1,
      missing_files: [{ path: '//textures/red.png', kind: 'image', reason: 'not in the upload' }],
    }));
    fixture.componentRef.setInput('blenderSeries', '2.9');
    fixture.detectChanges();
    const root = fixture.nativeElement as HTMLElement;
    expect(root.querySelector('.scene-line')!.textContent).toBe('Animation 0 to 48, 640 x 360, Cycles');
    expect(root.querySelector('details')!.open).toBeFalse();
    expect(root.querySelector('details dl')!.textContent).toContain('CamMain');
    const seen = Array.from(root.querySelectorAll('.note'), note => note.textContent).join(' ');
    for (const text of ['needs Blender 3.6 or newer', 'The compositor is used.', '//textures/red.png', 'and 1 more']) {
      expect(seen).toContain(text);
    }
  });
});
