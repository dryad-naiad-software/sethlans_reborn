// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { MAT_DIALOG_DATA, MatDialogRef } from '@angular/material/dialog';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { ResetPasswordDialogComponent } from './reset-password-dialog.component';
import { UserCreateDialogComponent } from './user-create-dialog.component';
import { USERS_URL, userRow } from './users.fixtures';

describe('user dialogs (UR-WEB-5)', () => {
  let http: HttpTestingController;
  let ref: jasmine.SpyObj<MatDialogRef<unknown>>;

  function configure(): void {
    ref = jasmine.createSpyObj('MatDialogRef', ['close']);
    TestBed.configureTestingModule({
      imports: [NoopAnimationsModule],
      providers: [
        provideHttpClient(), provideHttpClientTesting(),
        { provide: MatDialogRef, useValue: ref },
        { provide: MAT_DIALOG_DATA, useValue: userRow({ id: 5, username: 'ana' }) },
      ],
    });
    http = TestBed.inject(HttpTestingController);
  }

  afterEach(() => http.verify());

  it('UR-WEB-5: create posts the form (admin and Unreal ticks) and closes with the new row', () => {
    configure();
    const fixture = TestBed.createComponent(UserCreateDialogComponent);
    fixture.detectChanges();
    fixture.componentInstance.form.setValue({
      username: 'fresh', password: 'a-good-pass-1', email: '', is_admin: true, may_send_unreal: true,
    });
    fixture.componentInstance.submit();
    const req = http.expectOne(USERS_URL);
    expect(req.request.method).toBe('POST');
    expect(req.request.body).toEqual({ username: 'fresh', password: 'a-good-pass-1', is_admin: true, may_send_unreal: true });
    const made = userRow({ id: 9, username: 'fresh' });
    req.flush(made);
    expect(ref.close).toHaveBeenCalledWith(made);
  });

  it('UR-WEB-5: create shows field errors and a coded refusal, keeps the input and stays open', () => {
    configure();
    const fixture = TestBed.createComponent(UserCreateDialogComponent);
    fixture.detectChanges();
    fixture.componentInstance.form.patchValue({ username: 'ana', password: 'x' });
    fixture.componentInstance.submit();
    http.expectOne(USERS_URL).flush({ username: ['That name is taken.'] }, { status: 400, statusText: 'x' });
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('.username-error').textContent).toBe('That name is taken.');
    expect(fixture.componentInstance.form.value.username).toBe('ana');

    fixture.componentInstance.submit();
    http.expectOne(USERS_URL).flush({ code: 'busy', detail: 'Another change is running. Try again.' },
      { status: 409, statusText: 'x' });
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('.form-error').textContent).toContain('Another change is running');

    fixture.componentInstance.submit();
    http.expectOne(USERS_URL).flush({ code: 'not_admin', detail: 'Only an administrator may do this.' },
      { status: 403, statusText: 'x' });
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('.form-error')).toBeNull();
    expect(ref.close).not.toHaveBeenCalled();
  });

  it('UR-WEB-5: reset posts the password to reset-password/ and closes with the row', () => {
    configure();
    const fixture = TestBed.createComponent(ResetPasswordDialogComponent);
    fixture.detectChanges();
    fixture.componentInstance.form.setValue({ password: 'another-good-1' });
    fixture.componentInstance.submit();
    const req = http.expectOne(`${USERS_URL}5/reset-password/`);
    expect(req.request.method).toBe('POST');
    expect(req.request.body).toEqual({ password: 'another-good-1' });
    req.flush(userRow({ id: 5 }));
    expect(ref.close).toHaveBeenCalled();
  });

  it('UR-WEB-5: a refused reset shows the password errors and keeps the dialog open', () => {
    configure();
    const fixture = TestBed.createComponent(ResetPasswordDialogComponent);
    fixture.detectChanges();
    fixture.componentInstance.form.setValue({ password: 'short' });
    fixture.componentInstance.submit();
    http.expectOne(`${USERS_URL}5/reset-password/`)
      .flush({ password: ['This password is too short.'] }, { status: 400, statusText: 'x' });
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('.error').textContent).toContain('too short');
    expect(ref.close).not.toHaveBeenCalled();
  });
});
