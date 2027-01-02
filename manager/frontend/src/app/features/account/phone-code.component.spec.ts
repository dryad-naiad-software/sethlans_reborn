// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ON, PhoneCodePage } from './phone-code.harness.spec';

describe('The phone code on the Account page', () => {
  let page: PhoneCodePage;

  beforeEach(() => { page = new PhoneCodePage(); });
  afterEach(() => page.end());

  it('shows since when it is on, warns of few paper codes, and lists the computers', async () => {
    await page.render({ ...ON, backup_codes_left: 2 });
    expect(page.text('.state')).toBe('On since Jan 5, 2027. Only 2 paper codes left. Make new ones.');
    expect(page.find('.left')!.classList).toContain('few');
    expect(page.text('.computer .name')).toBe('Firefox on Windows (this computer)');
    expect(page.text('.computer .until')).toBe('Asks again on' + 'Feb 5');
  });

  it('forgets a computer, and the heading gets the focus of its button', async () => {
    await page.render(ON);
    page.find('.forget')!.focus();
    await page.click('.forget');
    await page.click('.forget'); // a double click asks once
    await page.answer('computers/3/', null, 204);
    expect(document.querySelectorAll('.computer').length).toBe(1);
    expect(document.activeElement).toBe(page.find('h2'));
  });

  it('says when the state cannot be read, and tries again', async () => {
    await page.render(ON);
    page.fixture.componentInstance.load();
    await page.answer('', {}, 500);
    expect(page.text('.failed')).toBe('The phone code setting could not be read.');
    await page.click('.try-again');
    await page.answer('', ON);
    expect(page.find('.state')).not.toBeNull();
  });
});
