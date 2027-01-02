// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { MatDialog } from '@angular/material/dialog';
import { MatSnackBar } from '@angular/material/snack-bar';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { provideRouter } from '@angular/router';
import { of } from 'rxjs';
import { AuthService } from '../../core/services/auth.service';
import { ADMIN_USER, AuthStub } from '../../core/services/auth.fixtures';
import { NEW_SETTINGS, SETTINGS_URL, USERS_URL, userRow } from './users.fixtures';
import { UsersPageComponent } from './users-page.component';

const SAM = userRow({ id: 2, username: 'sam', second_step: true });
const ROWS = [userRow({ id: 1, username: 'admin', role: 'admin', second_step: true }), SAM, userRow({ id: 3, username: 'kim' })];
const ENTRY = 'Turn off phone code';
const OFF_URL = `${USERS_URL}2/second-step-off/`;

describe('the phone code on the Users page', () => {
  let fixture: ComponentFixture<UsersPageComponent>;
  let http: HttpTestingController;
  let dialog: jasmine.SpyObj<MatDialog>;
  let snack: jasmine.SpyObj<MatSnackBar>;

  beforeEach(() => {
    dialog = jasmine.createSpyObj('MatDialog', ['open']);
    snack = jasmine.createSpyObj('MatSnackBar', ['open']);
    TestBed.configureTestingModule({
      imports: [UsersPageComponent, NoopAnimationsModule],
      providers: [
        provideHttpClient(), provideHttpClientTesting(), provideRouter([]),
        { provide: MatDialog, useValue: dialog },
        { provide: MatSnackBar, useValue: snack },
        { provide: AuthService, useValue: new AuthStub(ADMIN_USER) },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(UsersPageComponent);
    fixture.detectChanges();
    http.expectOne(SETTINGS_URL).flush(NEW_SETTINGS);
    http.expectOne(USERS_URL).flush(ROWS);
    fixture.detectChanges();
  });

  afterEach(() => http.verify());

  const cell = (name: string): string =>
    fixture.nativeElement.querySelector(`tr[data-name=${name}] .phone-code-cell`).lastChild.textContent.trim();
  const menuOf = (name: string): HTMLButtonElement[] => {
    fixture.nativeElement.querySelector(`tr[data-name=${name}] .more-button`).click();
    fixture.detectChanges();
    return Array.from(document.querySelectorAll<HTMLButtonElement>('.cdk-overlay-container [mat-menu-item]'));
  };
  const entry = (name: string): HTMLButtonElement | undefined => menuOf(name).find(item => item.textContent!.trim() === ENTRY);
  const turnOff = (sure: boolean): void => {
    dialog.open.and.returnValue({ afterClosed: () => of(sure) } as never);
    entry('sam')!.click();
    fixture.detectChanges();
  };

  it('shows for each account whether it is on', () => {
    expect([cell('admin'), cell('sam'), cell('kim')]).toEqual(['on', 'on', 'off']);
  });

  it('offers to turn it off after "Reset password" where it is on', () => {
    const names = menuOf('sam').map(item => item.textContent!.trim());
    expect(names[names.indexOf('Reset password') + 1]).toBe(ENTRY);
  });

  it('offers nothing where it is off', () => {
    expect(entry('kim')).toBeUndefined();
  });

  it('cannot be turned off here for oneself', () => {
    expect(entry('admin')!.disabled).toBeTrue();
  });

  it('asks first and does nothing on Cancel', () => {
    turnOff(false);
    expect(dialog.open.calls.mostRecent().args[1]!.data).toEqual({
      title: 'Turn off phone code', confirmText: 'Turn off',
      message: 'Turn off the phone code of sam? They then sign in with the password alone, and are signed out everywhere. '
        + 'Do this only when you are sure that sam asked for it.',
    });
    http.expectNone(OFF_URL);
    expect(cell('sam')).toBe('on');
  });

  it('turns it off after the question and shows the answer', () => {
    turnOff(true);
    http.expectOne({ url: OFF_URL, method: 'POST' }).flush({ ...SAM, second_step: false });
    fixture.detectChanges();
    expect(cell('sam')).toBe('off');
  });

  it('says a refusal in its own words and reads the list again, also when the account is gone', () => {
    turnOff(true);
    http.expectOne(OFF_URL).flush({ code: 'not_found', detail: 'This account does not exist.' }, { status: 404, statusText: 'x' });
    expect(snack.open.calls.mostRecent().args[0]).toBe('This account does not exist.');
    http.expectOne(USERS_URL).flush(ROWS.slice(0, 1));
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelectorAll('tr.user').length).toBe(1);
  });
});
