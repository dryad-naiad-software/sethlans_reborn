// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { MatSnackBar } from '@angular/material/snack-bar';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { ViewportService } from '../../core/services/viewport.service';
import { SecondStepState } from '../../core/services/second-step.service';
import { PhoneCodeComponent } from './phone-code.component';

export const URL = '/api/auth/second-step/';
export const OFF: SecondStepState = { on: false, turned_on_at: null, backup_codes_left: 0, computers: [] };
export const ON: SecondStepState = {
  on: true, turned_on_at: '2027-01-05T12:00:00Z', backup_codes_left: 8,
  computers: [3, 4].map(id => ({
    id, browser: id === 3 ? 'Firefox on Windows' : 'Safari on macOS', this_computer: id === 3,
    created_at: '2027-01-06T12:00:00Z', last_used_at: '2027-01-09T12:00:00Z', expires_at: '2027-02-05T12:00:00Z',
  })),
};
export const SET_UP = { qr: ['101', '010', '101'], key: 'ABCD EFGH IJKL MNOP', uri: 'otpauth://totp/Sethlans%3Aana?secret=ABCD', expires_in: 600 };
export const CODES = ['AAAA-BBBB-CCCC', 'DDDD-EEEE-FFFF'];

/** The section with its real dialogs, and what a test does there. */
export class PhoneCodePage {
  http!: HttpTestingController;
  fixture!: ComponentFixture<PhoneCodeComponent>;
  phone = false;

  async render(state: SecondStepState): Promise<void> {
    TestBed.configureTestingModule({
      imports: [PhoneCodeComponent, NoopAnimationsModule],
      providers: [
        provideHttpClient(), provideHttpClientTesting(),
        { provide: MatSnackBar, useValue: jasmine.createSpyObj('MatSnackBar', ['open']) },
        { provide: ViewportService, useValue: { phone: () => this.phone } },
      ],
    });
    this.http = TestBed.inject(HttpTestingController);
    this.fixture = TestBed.createComponent(PhoneCodeComponent);
    document.body.appendChild(this.fixture.nativeElement);
    this.fixture.autoDetectChanges();
    await this.answer('', state);
  }

  /** In the whole document, because the dialog stands beside the component. */
  find<T extends HTMLElement>(selector: string): T | null {
    return document.querySelector<T>(selector);
  }

  text(selector: string): string | undefined {
    return this.find(selector)?.textContent?.replace(/\s+/g, ' ').trim();
  }

  async settle(): Promise<void> {
    this.fixture.detectChanges();
    await this.fixture.whenStable();
  }

  async click(selector: string): Promise<void> {
    const target = this.find(selector)!;
    target.focus(); // as a real click does
    target.click();
    await this.settle();
  }

  type(selector: string, value: string): void {
    const input = this.find<HTMLInputElement>(selector)!;
    input.value = value;
    input.dispatchEvent(new Event('input'));
  }

  async answer(route: string, body: object | null, status = 200): Promise<void> {
    this.http.expectOne(URL + route).flush(body, { status, statusText: 'x' });
    await this.settle();
  }

  async escape(): Promise<void> {
    document.body.dispatchEvent(new KeyboardEvent('keydown', { keyCode: 27, key: 'Escape', bubbles: true } as KeyboardEventInit));
    this.find('.cdk-overlay-backdrop')?.click();
    await this.settle();
  }

  /** From "Set up" to the picture. */
  async toPicture(): Promise<void> {
    await this.click('.set-up');
    this.type('input[type=password]', 'secret');
    await this.click('.go');
    await this.answer('start/', SET_UP);
  }

  async toPaperCodes(): Promise<void> {
    await this.toPicture();
    this.type('input.code', '123456');
    await this.click('.go');
    await this.answer('confirm/', { backup_codes: CODES });
  }

  end(): void {
    this.http.verify();
    this.fixture.nativeElement.remove();
  }
}
