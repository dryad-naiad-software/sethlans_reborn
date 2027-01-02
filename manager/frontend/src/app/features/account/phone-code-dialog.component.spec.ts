// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { CODES, OFF, ON, PhoneCodePage, SET_UP, URL } from './phone-code.harness.spec';

describe('The phone code dialogs', () => {
  let page: PhoneCodePage;

  beforeEach(() => { page = new PhoneCodePage(); });
  afterEach(() => page.end());

  it('asks only for the password at first, then shows picture, address and key, and turns it on', async () => {
    await page.render(OFF);
    await page.click('.set-up');
    expect(page.find('input.code')).toBeNull();
    await page.click('.go'); // nothing typed: nothing asked
    page.type('input[type=password]', 'secret');
    await page.click('.go');
    const start = page.http.expectOne(URL + 'start/');
    expect(start.request.body).toEqual({ password: 'secret' });
    start.flush(SET_UP);
    await page.settle();
    expect(document.querySelectorAll('app-qr-picture .ink').length).toBe(5);
    expect(page.find('app-qr-picture svg')!.getAttribute('viewBox')).toBe('0 0 11 11');
    expect(page.text('.key')).toBe('ABCD EFGH' + 'IJKL MNOP');
    expect(document.activeElement).toBe(page.find('input.code'));

    page.type('input.code', '123 456');
    await page.click('.go');
    const confirm = page.http.expectOne(URL + 'confirm/');
    expect(confirm.request.body).toEqual({ code: '123 456' });
    confirm.flush({ backup_codes: CODES });
    await page.settle();
    expect(page.text('.codes')).toContain(CODES[1]);
    expect(page.text('.done-text')).toBe(
      'The phone code is on. You were signed out on your other computers. Connected editors stay connected.');
  });

  it('cannot be closed or left before the paper codes are saved, and keeps none afterwards', async () => {
    await page.render(OFF);
    await page.toPaperCodes();
    await page.escape();
    expect(page.find('app-paper-codes')).not.toBeNull();
    expect(page.fixture.componentInstance.holdsPage()).toBeTrue();
    const leave = new Event('beforeunload', { cancelable: true });
    page.fixture.componentInstance.warn(leave);
    expect(leave.defaultPrevented).toBeTrue();
    expect(page.find<HTMLButtonElement>('.done')!.disabled).toBeTrue();

    await page.click('app-paper-codes input[type=checkbox]');
    expect(page.fixture.componentInstance.holdsPage()).toBeFalse();
    await page.click('.done');
    await page.answer('', ON);
    expect(document.body.textContent).not.toContain(CODES[0]);
    expect(document.activeElement).withContext('"Set up" is gone').toBe(page.find('h2'));
  });

  it('cannot be closed while the paper codes are on the way', async () => {
    await page.render(OFF);
    await page.toPicture();
    page.type('input.code', '123456');
    page.find('.go')!.click(); // a double click asks once
    await page.click('.go');
    await page.escape();
    expect(page.fixture.componentInstance.holdsPage()).toBeTrue();
    await page.answer('confirm/', { backup_codes: CODES });
    expect(page.find('app-paper-codes')).not.toBeNull();
  });

  it('may be closed at the picture, where nothing is lost', async () => {
    await page.render(OFF);
    await page.toPicture();
    await page.escape();
    await page.answer('', OFF);
    expect(page.find('app-phone-code-dialog')).toBeNull();
  });

  it('shows a refused first code at its field and selects it', async () => {
    await page.render(OFF);
    await page.toPicture();
    page.type('input.code', '123456');
    await page.click('.go');
    await page.answer('confirm/', { code: 'second_step_changed', detail: 'Changed somewhere else.' }, 409);
    expect(page.find('input.code')!.getAttribute('aria-invalid')).withContext('not about the code').toBe('false');
    await page.click('.go');
    const detail = "The manager's clock and your phone differ by about 4 minutes. Correct the clock, then try again.";
    await page.answer('confirm/', { code: 'clock_differs', detail }, 400);
    expect(page.text('.error')).toBe(detail);
    const field = page.find<HTMLInputElement>('input.code')!;
    expect(field.getAttribute('aria-invalid')).toBe('true');
    expect([document.activeElement, field.selectionEnd]).toEqual([field, 6]);
  });

  it('goes back to the password when the set-up has ended', async () => {
    await page.render(OFF);
    await page.toPicture();
    page.type('input.code', '123456');
    await page.click('.go');
    await page.answer('confirm/', { code: 'set_up_expired', detail: 'This set-up has ended. Start again.' }, 409);
    expect(page.text('.error')).toBe('This set-up has ended. Start again.');
    expect(page.find<HTMLInputElement>('input[type=password]')!.value).toBe('');
  });

  it('asks for a code too when it was turned on somewhere else meanwhile', async () => {
    await page.render(OFF);
    await page.click('.set-up');
    page.type('input[type=password]', 'secret');
    await page.click('.go');
    await page.answer('start/', { code: 'code_required', detail: 'Enter a code from your phone, or a paper code.' }, 400);
    expect(page.text('.error')).toBe('Enter a code from your phone, or a paper code.');
    expect(document.activeElement).toBe(page.find('input.code'));
    page.type('input.code', CODES[0]);
    await page.click('.go');
    const again = page.http.expectOne(URL + 'start/');
    expect(again.request.body).toEqual({ password: 'secret', code: CODES[0] });
  });

  it('a new phone needs a code and says that the old paper codes are void', async () => {
    await page.render(ON);
    await page.click('.new-phone');
    expect(page.text('h2[mat-dialog-title]')).toBe('Set up a new phone');
    page.type('input[type=password]', 'secret');
    await page.click('.go'); // the code is missing
    page.type('input.code', '123456');
    await page.click('.go');
    await page.answer('start/', SET_UP);
    page.type('input.code', '654321');
    await page.click('.go');
    await page.answer('confirm/', { backup_codes: CODES });
    expect(page.text('.done-text')).toMatch(/Connected editors stay connected\. Your old paper codes no longer work\.$/);
  });

  it('new paper codes come without a word about the phone', async () => {
    await page.render(ON);
    await page.click('.new-codes');
    page.type('input[type=password]', 'secret');
    page.type('input.code', '123456');
    await page.click('.go');
    await page.answer('backup-codes/', { backup_codes: CODES });
    expect(page.text('.codes')).toContain(CODES[0]);
    expect(page.find('.done-text')).toBeNull();
    expect(page.find('app-paper-codes .step')).toBeNull();
  });

  it('turning off puts a refusal at the field it is about, and then shows that it is off', async () => {
    await page.render(ON);
    await page.click('.turn-off');
    page.type('input[type=password]', 'wrong');
    page.type('input.code', '123456');
    await page.click('.go');
    await page.answer('off/', { code: 'wrong_password', detail: 'That password is not right.' }, 400);
    expect(page.text('.error')).toBe('That password is not right.');
    expect(document.activeElement).toBe(page.find('input[type=password]'));
    expect(page.find('input.code')!.getAttribute('aria-invalid')).toBe('false');

    await page.click('.go');
    await page.answer('off/', null, 204);
    await page.answer('', OFF);
    expect(page.find('.set-up')).not.toBeNull();
    expect(document.activeElement).toBe(page.find('h2'));
  });

  it('on a phone the link to the app comes first and the picture waits behind a link', async () => {
    page.phone = true;
    await page.render(OFF);
    await page.toPicture();
    expect(page.find('.open-app')!.getAttribute('href')).toBe(SET_UP.uri);
    expect(page.find('app-qr-picture')).toBeNull();
    expect(document.activeElement).withContext('no keyboard over the link').not.toBe(page.find('input.code'));
    await page.click('.show-picture');
    expect(page.find('app-qr-picture')).not.toBeNull();
  });
});
