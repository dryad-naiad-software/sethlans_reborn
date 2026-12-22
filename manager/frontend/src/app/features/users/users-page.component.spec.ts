// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { MatDialog } from '@angular/material/dialog';
import { MatSnackBar } from '@angular/material/snack-bar';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { of } from 'rxjs';
import { AuthService } from '../../core/services/auth.service';
import { ADMIN_USER, AuthStub } from '../../core/services/auth.fixtures';
import { UserRow } from '../../core/services/user-admin.service';
import { SETTINGS_URL, USERS_URL, userRow } from './users.fixtures';
import { UsersPageComponent } from './users-page.component';

const ROWS = [
  userRow({ id: 1, username: 'admin', role: 'admin' }),
  userRow({ id: 2, username: 'ana', project_count: 3 }),
  userRow({ id: 3, username: 'newbie', state: 'pending' }),
  userRow({ id: 4, username: 'old', state: 'deactivated' }),
];

describe('UsersPageComponent (UR-WEB-5)', () => {
  let fixture: ComponentFixture<UsersPageComponent>;
  let http: HttpTestingController;
  let dialog: jasmine.SpyObj<MatDialog>;
  let snack: jasmine.SpyObj<MatSnackBar>;
  let el: HTMLElement;

  beforeEach(() => {
    dialog = jasmine.createSpyObj('MatDialog', ['open']);
    snack = jasmine.createSpyObj('MatSnackBar', ['open']);
    TestBed.configureTestingModule({
      imports: [UsersPageComponent, NoopAnimationsModule],
      providers: [
        provideHttpClient(), provideHttpClientTesting(),
        { provide: MatDialog, useValue: dialog },
        { provide: MatSnackBar, useValue: snack },
        { provide: AuthService, useValue: new AuthStub(ADMIN_USER) },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(UsersPageComponent);
    fixture.detectChanges();
    http.expectOne(SETTINGS_URL).flush({ signup_enabled: false, signup_needs_approval: true, user_scene_limit_gb: null });
    http.expectOne(USERS_URL).flush(ROWS);
    fixture.detectChanges();
    el = fixture.nativeElement;
  });

  afterEach(() => http.verify());

  const rowOf = (name: string): HTMLElement =>
    Array.from(el.querySelectorAll('tr.mat-mdc-row')).find(r => r.textContent!.includes(name)) as HTMLElement;
  const click = (name: string, selector: string): void => {
    (rowOf(name).querySelector(selector) as HTMLElement).click();
    fixture.detectChanges();
  };
  const confirmWith = (answer: boolean): void => { dialog.open.and.returnValue({ afterClosed: () => of(answer) } as never); };
  const refuse = (url: string, method: string, body: object, status = 409): void => {
    const req = http.expectOne(r => r.url === url && r.method === method);
    req.flush(body, { status, statusText: 'x' });
    http.expectOne(USERS_URL).flush(ROWS);
    fixture.detectChanges();
  };

  it('UR-WEB-5: lists the accounts with role, state and projects; a pending one says it waits', () => {
    expect(el.querySelectorAll('tr.mat-mdc-row').length).toBe(4);
    expect(rowOf('newbie').querySelector('.state-cell')!.textContent).toContain('waiting for approval');
    expect(rowOf('ana').textContent).toContain('Never');
  });

  it('UR-WEB-5: a pending row offers only Approve and Reject', () => {
    expect(rowOf('newbie').querySelector('.approve-btn')).not.toBeNull();
    expect(rowOf('newbie').querySelector('.reject-btn')).not.toBeNull();
    expect(rowOf('newbie').querySelector('.role-btn')).toBeNull();
    expect(rowOf('ana').querySelector('.approve-btn')).toBeNull();
  });

  it('UR-WEB-5: Approve posts to approve/ and shows the returned row', () => {
    click('newbie', '.approve-btn');
    const req = http.expectOne(`${USERS_URL}3/approve/`);
    expect(req.request.method).toBe('POST');
    req.flush({ ...ROWS[2], state: 'active' });
    fixture.detectChanges();
    expect(rowOf('newbie').querySelector('.state-cell')!.textContent).toContain('active');
  });

  it('UR-WEB-5: Reject asks first, then posts to reject/ and drops the row', () => {
    confirmWith(false);
    click('newbie', '.reject-btn');
    http.expectNone(`${USERS_URL}3/reject/`);
    confirmWith(true);
    click('newbie', '.reject-btn');
    const req = http.expectOne(`${USERS_URL}3/reject/`);
    expect(req.request.method).toBe('POST');
    req.flush(null, { status: 204, statusText: 'No Content' });
    fixture.detectChanges();
    expect(rowOf('newbie')).toBeUndefined();
  });

  it('UR-WEB-5: Make admin patches is_admin true; Make user patches it false', () => {
    click('ana', '.role-btn');
    const req = http.expectOne(`${USERS_URL}2/`);
    expect(req.request.method).toBe('PATCH');
    expect(req.request.body).toEqual({ is_admin: true });
    req.flush({ ...ROWS[1], role: 'admin' });
    fixture.detectChanges();
    expect(rowOf('ana').querySelector('.role-btn')!.textContent).toContain('Make user');
  });

  it('UR-WEB-5: the Unreal tick patches may_send_unreal', () => {
    const box = rowOf('ana').querySelector('.unreal-box input') as HTMLInputElement;
    box.click();
    const req = http.expectOne(`${USERS_URL}2/`);
    expect(req.request.body).toEqual({ may_send_unreal: true });
    req.flush({ ...ROWS[1], may_send_unreal: true });
  });

  it('UR-WEB-5: Deactivate patches is_active false; a deactivated row offers Activate (true)', () => {
    click('ana', '.active-btn');
    const off = http.expectOne(`${USERS_URL}2/`);
    expect(off.request.body).toEqual({ is_active: false });
    off.flush({ ...ROWS[1], state: 'deactivated' });
    expect(rowOf('old').querySelector('.active-btn')!.textContent).toContain('Activate');
    click('old', '.active-btn');
    const on = http.expectOne(`${USERS_URL}4/`);
    expect(on.request.body).toEqual({ is_active: true });
    on.flush({ ...ROWS[3], state: 'active' });
  });

  it('UR-WEB-5: your own row cannot be demoted, deactivated or deleted', () => {
    const own = rowOf('admin');
    for (const cls of ['.role-btn', '.active-btn', '.delete-btn']) {
      expect((own.querySelector(cls) as HTMLButtonElement).disabled).toBe(true);
    }
  });

  it('UR-WEB-5: Delete says "3 projects move to you", then deletes and drops the row', () => {
    confirmWith(true);
    click('ana', '.delete-btn');
    const data = dialog.open.calls.mostRecent().args[1]!.data as { message: string };
    expect(data.message).toContain('3 projects move to you.');
    const req = http.expectOne(`${USERS_URL}2/`);
    expect(req.request.method).toBe('DELETE');
    req.flush({ moved_projects: 3 });
    fixture.detectChanges();
    expect(rowOf('ana')).toBeUndefined();
    expect(snack.open.calls.mostRecent().args[0]).toContain('3 projects move to you.');
  });

  it('UR-WEB-5: a cancelled Delete calls nothing', () => {
    confirmWith(false);
    click('ana', '.delete-btn');
    expect(dialog.open).toHaveBeenCalled();
    http.expectNone(`${USERS_URL}2/`);
  });

  it('UR-WEB-5, UR-SI-6: a refused change (409) shows the refusal detail, not "Permission denied", and reloads', () => {
    click('ana', '.role-btn');
    refuse(`${USERS_URL}2/`, 'PATCH', { code: 'last_admin', detail: 'The last admin cannot be changed.' });
    const shown = el.querySelector('.page-error')!.textContent!;
    expect(shown).toContain('The last admin cannot be changed.');
    expect(shown).not.toContain('Permission denied');
  });

  it('UR-WEB-5, UR-SI-6: a refused delete (409) shows its detail', () => {
    confirmWith(true);
    click('ana', '.delete-btn');
    refuse(`${USERS_URL}2/`, 'DELETE', { code: 'in_use', detail: 'This account still owns something that cannot be moved.' });
    expect(el.querySelector('.page-error')!.textContent).toContain('still owns something');
  });

  it('UR-WEB-5, UR-SI-6: a 403 shows no inline line and does not reload (the interceptor speaks)', () => {
    click('ana', '.role-btn');
    http.expectOne(`${USERS_URL}2/`).flush({ code: 'not_admin', detail: 'Only an administrator may do this.' },
      { status: 403, statusText: 'x' });
    http.expectNone(USERS_URL);
    fixture.detectChanges();
    expect(el.querySelector('.page-error')).toBeNull();
    expect((rowOf('ana').querySelector('.role-btn') as HTMLButtonElement).disabled).toBe(false);
  });

  it('UR-WEB-5: a row waits (buttons disabled) while its request runs', () => {
    click('ana', '.role-btn');
    for (const cls of ['.role-btn', '.active-btn', '.reset-btn', '.delete-btn']) {
      expect((rowOf('ana').querySelector(cls) as HTMLButtonElement).disabled).toBe(true);
    }
    http.expectOne(`${USERS_URL}2/`).flush(ROWS[1]);
    fixture.detectChanges();
    expect((rowOf('ana').querySelector('.role-btn') as HTMLButtonElement).disabled).toBe(false);
  });

  it('UR-WEB-5: a refused Unreal tick (403) puts the box back to the row', () => {
    const box = rowOf('ana').querySelector('.unreal-box input') as HTMLInputElement;
    box.click();
    fixture.detectChanges();
    expect(box.checked).toBe(true);
    http.expectOne(`${USERS_URL}2/`).flush({ code: 'not_admin', detail: 'Only an administrator may do this.' },
      { status: 403, statusText: 'x' });
    fixture.detectChanges();
    expect((rowOf('ana').querySelector('.unreal-box input') as HTMLInputElement).checked).toBe(false);
  });

  it('UR-WEB-5: an admin row shows the Unreal tick ticked and disabled (admins may always)', () => {
    const box = rowOf('admin').querySelector('.unreal-box input') as HTMLInputElement;
    expect(box.checked).toBe(true);
    expect(box.disabled).toBe(true);
  });

  it('UR-MG-1: shows the created date and the scene total of each account', () => {
    expect(rowOf('ana').textContent).toContain('Dec 1, 2026');
    expect(rowOf('ana').querySelector('.scenes-cell')!.textContent).toBe('0.00 GB');
  });

  it('UR-WEB-5: Create account opens the dialog and adds the made row', () => {
    const made: UserRow = userRow({ id: 9, username: 'fresh' });
    dialog.open.and.returnValue({ afterClosed: () => of(made) } as never);
    (el.querySelector('.create-btn') as HTMLElement).click();
    fixture.detectChanges();
    expect(rowOf('fresh')).toBeDefined();
  });

  it('UR-WEB-5: Reset password opens its dialog and says the person must choose a new one', () => {
    dialog.open.and.returnValue({ afterClosed: () => of(ROWS[1]) } as never);
    click('ana', '.reset-btn');
    expect(snack.open.calls.mostRecent().args[0]).toContain('ana must choose a new password');
  });
});
