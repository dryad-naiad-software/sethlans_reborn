// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { setupForm } from '../setup.fixtures';
import { PasswordConfirm, SetupForm } from '../setup.types';
import { SetupPagePasswordComponent } from './setup-page-password.component';

describe('SetupPagePasswordComponent', () => {
  let fixture: ComponentFixture<SetupPagePasswordComponent>;
  let form: SetupForm;
  let confirm: PasswordConfirm;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [SetupPagePasswordComponent, NoopAnimationsModule],
    }).compileComponents();
    fixture = TestBed.createComponent(SetupPagePasswordComponent);
    form = setupForm();
    confirm = { admin: '', worker: '', same: false };
  });

  function render(): void {
    fixture.componentRef.setInput('form', form);
    fixture.componentRef.setInput('confirm', confirm);
    fixture.detectChanges();
  }

  const fields = (): HTMLInputElement[] => Array.from(fixture.nativeElement.querySelectorAll('input[type=password]'));
  const tick = (): HTMLElement | null => fixture.nativeElement.querySelector('.same-password');

  /** FR-WZ-1: the password is never sent back; an empty field keeps it. */
  for (const [set, placeholder] of [[true, 'Empty: keep the current password'], [false, '']] as const) {
    it(`says what an empty password does (stored: ${set})`, () => {
      form.worker.ui_password_set = set;
      render();
      expect(fields()[0].value).toBe('');
      expect(fields()[0].placeholder).toBe(placeholder);
    });
  }

  it("#882 needs no field while the admin's password is used", () => {
    confirm.same = true;
    render();
    expect(tick()).not.toBeNull();
    expect(fields().length).toBe(0);
  });

  const alone: [string, (f: SetupForm) => void][] = [
    ['a computer that only renders', f => { f.mode = 'worker'; }],
    ['admin accounts that are kept', f => { f.admin.keep_existing = true; }],
  ];
  for (const [why, edit] of alone) {
    it(`#882 asks for its own password with ${why}, whatever was ticked before`, () => {
      confirm.same = true;
      edit(form);
      render();
      expect(tick()).toBeNull();
      expect(fields().length).toBe(2);
    });
  }
});
