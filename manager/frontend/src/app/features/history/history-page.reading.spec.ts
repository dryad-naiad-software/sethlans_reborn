// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { of, throwError } from 'rxjs';
import { HistoryHarness, SINCE, answer, entry } from './history-page.harness.spec';

describe('How the History page reads on (#885)', () => {
  let page: HistoryHarness;

  beforeEach(() => { page = new HistoryHarness(); });

  it('#885: "Show more" goes on from the last line in the same period', async () => {
    page.list.and.returnValue(of(answer([entry(2)], 'place')));
    await page.open();
    page.list.and.returnValue(of(answer([entry(1)])));
    await page.press('.show-more');
    expect(page.last()).toEqual(jasmine.objectContaining({ cursor: 'place', since: SINCE }));
    expect(page.whats()).toEqual(['Walk, Frame 2', 'Walk, Frame 1']);
    expect(page.button('.show-more')).toBeNull();
  });

  it('#885: an error keeps the list, says when it is an earlier one, and can be tried again', async () => {
    await page.open();
    page.list.and.returnValue(throwError(() => ({ status: 503 })));
    await page.choose('result', 'failed');
    expect(page.text('.problem')).toBe('The history could not be read. The list below is from before. Try again');
    expect(page.whats().length).toBe(2);
    page.list.and.returnValue(of(answer([entry(9)])));
    page.button('.again')!.click();
    await page.settle();
    expect([page.text('.problem'), page.whats()]).toEqual(['', ['Walk, Frame 9']] as never);
  });

  it('#885: the list stands still when something ended; a button shows it', async () => {
    await page.open();
    const since = entry(2).ended_at;
    expect(page.newer()).toEqual(jasmine.objectContaining({ since, limit: 1 }));
    page.looked.next(answer([entry(2)])); // still the newest one that is shown
    page.router.detectChanges();
    expect(page.button('.show-new')).toBeNull();
    page.looked.next(answer([entry(3)]));
    page.router.detectChanges();
    expect(page.whats().length).toBe(2);
    expect(page.newer()).toBeNull(); // it is known already
    page.list.and.returnValue(of(answer([entry(3), entry(2)])));
    page.button('.show-new')!.click();
    page.router.detectChanges();
    expect(page.whats()[0]).toBe('Walk, Frame 3');
    expect(page.button('.show-new')).toBeNull();
  });

  it('#885: what was found for an earlier choice says nothing about the list that is shown now', async () => {
    await page.open();
    page.newer();
    page.list.and.returnValue(of(answer([entry(2)])));
    await page.choose('result', 'failed');
    page.looked.next(answer([entry(3)]));
    page.router.detectChanges();
    expect(page.button('.show-new')).toBeNull();
  });

  for (const left of [null, 'further']) {
    it(`#885: the focus goes to the first new line ${left ? 'also when more is left' : 'on the last page'}`, async () => {
      page.list.and.returnValue(of(answer([entry(3)], 'place')));
      await page.open();
      page.list.and.returnValue(of(answer([entry(2), entry(1)], left)));
      await page.press('.show-more');
      expect(!!page.button('.show-more')).toBe(!!left);
      expect(document.activeElement).toBe(page.el.querySelectorAll('.what')[1]);
    });
  }

  it('#885: "Show more" says beside itself that it failed, keeps the focus, and is pressed again', async () => {
    page.list.and.returnValue(of(answer([entry(2)], 'place')));
    await page.open();
    page.list.and.returnValue(throwError(() => ({ status: 503 })));
    await page.press('.show-more');
    expect([page.text('.below .problem'), page.button('.again')]).toEqual(['More could not be read.', null]);
    expect(document.activeElement).toBe(page.button('.show-more'));
    page.list.and.returnValue(of(answer([entry(1)], 'further')));
    await page.press('.show-more');
    expect([page.text('.below .problem'), page.whats().length]).toEqual(['', 2]);
  });

  it('#885: the focus goes to the title when the new renders cannot be read, also after "Show more"', async () => {
    page.list.and.returnValue(of(answer([entry(2)], 'place')));
    await page.open();
    page.list.and.returnValue(of(answer([entry(1)])));
    await page.press('.show-more');
    page.find(entry(3));
    page.list.and.returnValue(throwError(() => ({ status: 503 })));
    await page.press('.show-new');
    expect(page.button('.show-new')).toBeNull();
    expect(document.activeElement).toBe(page.el.querySelector('h1'));
  });

  it('#885: "today" becomes "yesterday" on a page that stays open', async () => {
    jasmine.clock().install();
    try {
      const evening = new Date(2026, 5, 15, 23, 0);
      jasmine.clock().mockDate(evening);
      page.list.and.returnValue(of(answer([entry(1, { ended_at: evening.toISOString() })])));
      await page.open();
      expect(page.text('.ended')).toBe('today, 23:00');
      jasmine.clock().mockDate(new Date(2026, 5, 16, 8, 0));
      page.newer(); // the page looks for something newer
      page.router.detectChanges();
      expect(page.text('.ended')).toBe('yesterday, 23:00');
    } finally {
      jasmine.clock().uninstall();
    }
  });
});
