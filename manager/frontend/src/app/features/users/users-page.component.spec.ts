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

const ROWS = [
  userRow({ id: 1, username: 'admin', role: 'admin' }),
  userRow({ id: 2, username: 'ana', email: 'ana@example.com', project_count: 3 }),
  userRow({ id: 3, username: 'newbie', email: 'new@example.com', state: 'pending' }),
  userRow({ id: 4, username: 'old', state: 'deactivated' }),
];

describe('UsersPageComponent (UR-WEB-5, #883)', () => {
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
    el = fixture.nativeElement;
  });

  afterEach(() => http.verify());

  const rowOf = (name: string): HTMLElement | null => el.querySelector(`tr[data-name=${name}]`);
  const press = (selector: string): void => {
    (el.querySelector(selector) as HTMLElement).click();
    fixture.detectChanges();
  };
  const menuItems = (): HTMLButtonElement[] => Array.from(document.querySelectorAll('.cdk-overlay-container [mat-menu-item]'));
  const openMenu = (name: string): void => {
    (rowOf(name)!.querySelector('.more-button') as HTMLElement).click();
    fixture.detectChanges();
  };
  // From the end: a menu used just before may still be closing.
  const choose = (name: string, entry: string): void => {
    openMenu(name);
    menuItems().reverse().find(item => item.textContent!.trim() === entry)!.click();
    fixture.detectChanges();
  };
  const answer = (sure: unknown): void => { dialog.open.and.returnValue({ afterClosed: () => of(sure) } as never); };
  const question = (): string => (dialog.open.calls.mostRecent().args[1]!.data as { message: string }).message;
  const said = (): string => snack.open.calls.mostRecent().args[0];

  it('shows who waits on top and everybody else in the table, with all that is known', () => {
    expect(el.querySelector('.sentence')!.textContent).toBe('3 people, 1 waiting.');
    expect(el.querySelector('app-sign-up-box')!.textContent).toContain('newbie asks for an account');
    expect(el.querySelector('app-sign-up-box .email')!.textContent).toBe('new@example.com');
    expect(rowOf('newbie')).toBeNull();
    const ana = rowOf('ana')!.textContent!;
    for (const text of ['ana@example.com', 'created Dec 1, 2026', 'Person', 'Active', '3', '0 GB', 'no', 'never']) {
      expect(ana).toContain(text);
    }
    expect(rowOf('old')!.textContent).toContain('Switched off');
    expect(rowOf('admin')!.querySelector('.you')).not.toBeNull();
    expect(rowOf('admin')!.querySelector('.unreal-cell')!.textContent).toContain('yes'); // admins always may
  });

  it('accepts without a question and moves the person into the table', () => {
    press('.accept');
    const req = http.expectOne(`${USERS_URL}3/approve/`);
    expect((el.querySelector('.refuse') as HTMLElement).getAttribute('aria-disabled')).toBe('true');
    press('.refuse'); // does nothing while the answer is on its way
    expect(dialog.open).not.toHaveBeenCalled();
    req.flush({ ...ROWS[2], state: 'active' });
    fixture.detectChanges();
    expect(el.querySelector('app-sign-up-box')).toBeNull();
    expect(rowOf('newbie')).not.toBeNull();
  });

  it('refuses only after a question that names the person', () => {
    answer(false);
    press('.refuse');
    expect(question()).toContain('Refuse newbie?');
    http.expectNone(`${USERS_URL}3/reject/`);
    answer(true);
    press('.refuse');
    http.expectOne(`${USERS_URL}3/reject/`).flush(null, { status: 204, statusText: 'x' });
    fixture.detectChanges();
    expect(el.querySelector('app-sign-up-box')).toBeNull();
  });

  const changes: [string, string, object, boolean][] = [
    ['ana', 'Make admin', { is_admin: true }, true],
    ['ana', 'Let use Unreal', { may_send_unreal: true }, false],
    ['ana', 'Switch off account', { is_active: false }, true],
    ['old', 'Switch on account', { is_active: true }, false],
  ];
  changes.forEach(([name, entry, body, asks]) => {
    it(`"${entry}" sends one change${asks ? ' after a question' : ''} and shows the answer`, () => {
      const row = ROWS.find(user => user.username === name)!;
      answer(true);
      choose(name, entry);
      expect(dialog.open.calls.count()).toBe(asks ? 1 : 0);
      if (asks) expect(question()).toContain(name);
      const req = http.expectOne(`${USERS_URL}${row.id}/`);
      expect(req.request.method).toBe('PATCH');
      expect(req.request.body).toEqual(body);
      req.flush({ ...row, project_count: 77 });
      fixture.detectChanges();
      expect(rowOf(name)!.querySelector('.projects-cell')!.textContent).toContain('77');
    });
  });

  it('says before taking Unreal away, or the role of an admin without the permission, that queued renders wait', () => {
    const others = [{ ...ROWS[1], may_send_unreal: true }, { ...ROWS[3], role: 'admin' }, { ...ROWS[0], id: 5, username: 'boss', may_send_unreal: true }];
    fixture = TestBed.createComponent(UsersPageComponent);
    fixture.detectChanges();
    http.expectOne(SETTINGS_URL).flush(NEW_SETTINGS);
    http.expectOne(USERS_URL).flush(others);
    fixture.detectChanges();
    el = fixture.nativeElement;
    answer(false);
    choose('ana', 'Stop Unreal');
    expect(question()).toContain('the rest waits until you let them use Unreal again');
    choose('old', 'Make person');
    expect(question()).toContain('Their Unreal renders wait until you let them use Unreal.');
    choose('boss', 'Make person');
    expect(question()).not.toContain('Unreal');
  });

  it('reads the list after adding a person while it was not there, instead of showing one person as all', () => {
    fixture = TestBed.createComponent(UsersPageComponent);
    fixture.detectChanges();
    http.expectOne(SETTINGS_URL).flush(NEW_SETTINGS);
    http.expectOne(USERS_URL).flush(null, { status: 500, statusText: 'x' });
    fixture.detectChanges();
    el = fixture.nativeElement;
    const fresh = userRow({ id: 9, username: 'fresh' });
    answer(fresh);
    press('.add-person');
    expect(rowOf('fresh')).toBeNull();
    http.expectOne(USERS_URL).flush([...ROWS, fresh]);
    fixture.detectChanges();
    expect(el.querySelectorAll('tr.user').length).toBe(4);
  });

  it('keeps you from taking away your own role or account or resetting your own password, and says who can', () => {
    openMenu('admin');
    const state = Object.fromEntries(menuItems().map(item => [item.textContent!.trim(), item.disabled]));
    expect(state).toEqual({ 'Make person': true, 'Reset password': true, 'Switch off account': true, 'Delete': true });
    expect(document.querySelector('.cdk-overlay-container .note')!.textContent).toMatch(/Account page.*another admin/);
  });

  it('says before deleting how many projects move to whom, and after it how many did', () => {
    answer(false);
    choose('ana', 'Delete');
    expect(question()).toContain('3 projects move to you.');
    http.expectNone(`${USERS_URL}2/`);
    answer(true);
    choose('ana', 'Delete');
    http.expectOne({ url: `${USERS_URL}2/`, method: 'DELETE' }).flush({ moved_projects: 4 });
    fixture.detectChanges();
    expect(rowOf('ana')).toBeNull();
    expect(said()).toContain('4 projects move to you.');
  });

  it('UR-SI-6: a refusal is said in its own words, and the list is read again', () => {
    choose('ana', 'Let use Unreal');
    http.expectOne(`${USERS_URL}2/`).flush({ code: 'last_admin', detail: 'The last admin cannot be changed.' },
      { status: 409, statusText: 'x' });
    expect(said()).toBe('The last admin cannot be changed.');
    http.expectOne(USERS_URL).flush(ROWS.slice(0, 2));
    fixture.detectChanges();
    expect(rowOf('old')).toBeNull();
  });

  it('UR-SI-6: a 403 is left to the interceptor, and the menu works again', () => {
    choose('ana', 'Let use Unreal');
    http.expectOne(`${USERS_URL}2/`).flush({ code: 'not_admin', detail: 'x' }, { status: 403, statusText: 'x' });
    http.expectNone(USERS_URL);
    expect(snack.open).not.toHaveBeenCalled();
    openMenu('ana');
    expect(menuItems().some(item => item.disabled)).toBeFalse();
  });

  it('takes an account that is gone already as deleted', () => {
    answer(true);
    choose('ana', 'Delete');
    http.expectOne(`${USERS_URL}2/`).flush({ code: 'not_found', detail: 'x' }, { status: 404, statusText: 'x' });
    fixture.detectChanges();
    expect(rowOf('ana')).toBeNull();
    expect(snack.open).not.toHaveBeenCalled();
  });

  it('adds the person made in the dialog', () => {
    answer(userRow({ id: 9, username: 'fresh' }));
    press('.add-person');
    expect(rowOf('fresh')).not.toBeNull();
  });

  it('says after a new password that the person must choose their own', () => {
    answer(ROWS[1]);
    choose('ana', 'Reset password');
    expect(said()).toContain('ana must choose a new password');
  });

  it('puts the keyboard on the heading when the box it was on has gone', async () => {
    document.body.appendChild(el);
    (el.querySelector('.accept') as HTMLElement).focus();
    press('.accept');
    http.expectOne(`${USERS_URL}3/approve/`).flush({ ...ROWS[2], state: 'active' });
    fixture.detectChanges();
    await fixture.whenStable();
    expect(document.activeElement).toBe(el.querySelector('h1'));
  });
});
