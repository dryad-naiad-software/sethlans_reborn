// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, ElementRef, signal, viewChild } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { focusKeeper } from './keep-focus.util';

@Component({
  selector: 'app-test-page',
  standalone: true,
  template: `
    <h1 #heading tabindex="-1">Title</h1>
    @if (shown()) { <button type="button" class="goes">Goes</button> }
    <button type="button" class="stays">Stays</button>
  `,
})
class PageComponent {
  readonly heading = viewChild.required<ElementRef<HTMLElement>>('heading');
  readonly shown = signal(true);
  private readonly keepFocus = focusKeeper(this.heading);

  take(): void {
    this.keepFocus();
    this.shown.set(false);
  }
}

describe('focusKeeper (#863)', () => {
  const cases: [string, string | null, string][] = [
    ['goes to the heading when its element goes', '.goes', 'H1'],
    ['stays on an element that stays', '.stays', 'BUTTON'],
    ['is not taken when nothing on the page had it', null, 'BODY'],
  ];
  for (const [what, focused, expected] of cases) {
    it(`#863: the focus ${what}, and the page does not scroll`, () => {
      const fixture = TestBed.createComponent(PageComponent);
      fixture.detectChanges();
      const page: HTMLElement = fixture.nativeElement;
      const focus = spyOn(page.querySelector('h1')!, 'focus').and.callThrough();
      (document.activeElement as HTMLElement).blur();
      if (focused) page.querySelector<HTMLElement>(focused)!.focus();
      fixture.componentInstance.take();
      TestBed.tick();
      fixture.detectChanges();
      expect(page.querySelector('.goes')).toBeNull();
      expect(document.activeElement!.tagName).toBe(expected);
      if (expected === 'H1') expect(focus).toHaveBeenCalledOnceWith({ preventScroll: true });
    });
  }
});
