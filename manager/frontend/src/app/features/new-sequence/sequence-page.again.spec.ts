// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { TestBed } from '@angular/core/testing';
import { Subject, throwError } from 'rxjs';
import { SequenceDiscovery } from '../../core/services/sequence.types';
import { text } from '../projects/sequence.fixtures';
import { Page } from './sequence-page.harness.spec';

describe('A new sequence render, what goes wrong (#880)', () => {
  let page: Page;

  beforeEach(() => { page = new Page(); });
  afterEach(() => sessionStorage.clear());

  it('takes the focus to the refused field, else to the refusal, which goes once something is changed', async () => {
    await page.open();
    page.sequences.create.and.returnValue(throwError(() => ({ error: { map: ['No such map.'] } })));
    page.find('.start-render').focus();
    await page.click('.start-render');
    expect(document.activeElement).toBe(page.find('input[name=map]'));
    await page.type('map', '/Game/Maps/Night.Night');
    expect(page.el.querySelector('.refusal')).toBeNull();
    page.sequences.create.and.returnValue(throwError(() => ({ error: { frame_format: ['No EXR node.'] } })));
    await page.click('.start-render');
    expect(document.activeElement).toBe(page.find('.refusal'));
  });

  it('a reload while the shots are still being read keeps the shot of a new version', async () => {
    page.sequences.pollDiscovery.and.returnValue(new Subject<SequenceDiscovery>());
    await page.open({ version: '7', shot: 'sh020' });
    page.fixture.componentInstance.keep();
    TestBed.resetTestingModule();
    page = new Page();
    await page.open({ version: '7', shot: 'sh020' });
    await page.click('.start-render');
    expect(page.sent.shots).toEqual(['sh020']);
  });

  it('keeps the own ticks while the shots are read again, also over a reload', async () => {
    await page.open();
    await page.click('.read-shots');
    await page.choose('Ticked shots');
    await page.choose('sh010 (0-47)');
    const answer = new Subject<SequenceDiscovery>();
    page.sequences.pollDiscovery.and.returnValue(answer);
    await page.click('.read-shots');
    expect(page.find('.read-shots').getAttribute('aria-disabled')).toBe('true');
    page.fixture.componentInstance.keep();
    TestBed.resetTestingModule();
    page = new Page();
    await page.open();
    await page.click('.start-render');
    expect(page.sent.shots).toEqual(['sh020']);
  });

  it('chooses no frames when the earlier version cannot be read, and says why', async () => {
    page.sequences.get.and.returnValue(throwError(() => new Error('gone')));
    await page.open({ version: '7', shot: 'sh020' });
    expect(text(page.find('.refusal'))).toContain('could not be read, so its shot is not chosen');
    expect(text(page.find('.needs'))).toBe('Still needed: which frames.');
    expect(page.find<HTMLButtonElement>('.start-render').disabled).toBeTrue();
    await page.choose('Whole sequence');
    expect(page.el.querySelector('.refusal')).toBeNull();
    await page.click('.start-render');
    expect(page.sent.shots).toBeUndefined();
  });
});
