// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { MatDialog } from '@angular/material/dialog';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { provideRouter } from '@angular/router';
import { of } from 'rxjs';
import { NEW_SETTINGS, SETTINGS_URL } from '../users/users.fixtures';
import { SettingsComponent } from './settings.component';
import { versionRow } from './versions.fixtures';

const SHARE_URL = '/api/sethlans-share/';

describe('SettingsComponent (#883)', () => {
  let fixture: ComponentFixture<SettingsComponent>;
  let http: HttpTestingController;
  let dialog: jasmine.SpyObj<MatDialog>;
  let el: HTMLElement;

  beforeEach(() => {
    dialog = jasmine.createSpyObj('MatDialog', ['open']);
    TestBed.configureTestingModule({
      imports: [SettingsComponent, NoopAnimationsModule],
      providers: [provideHttpClient(), provideHttpClientTesting(), provideRouter([]), { provide: MatDialog, useValue: dialog }],
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(SettingsComponent);
    fixture.detectChanges();
    http.expectOne('/api/supported-versions/').flush([versionRow({ id: 2, series: '5.2' }), versionRow({ id: 1, series: '4.5' })]);
    http.expectOne('/api/queue-settings/').flush({ queue_paused: false });
    http.expectOne(SETTINGS_URL).flush(NEW_SETTINGS);
    http.expectOne(SHARE_URL).flush({ sethlans_share: '\\\\nas.example.lan\\old' });
    http.expectOne('/api/health/').flush({ version: '1.2.3' });
    fixture.detectChanges();
    el = fixture.nativeElement;
  });

  afterEach(() => http.verify());

  const press = (selector: string): void => { (el.querySelector(selector) as HTMLElement).click(); fixture.detectChanges(); };
  const text = (selector: string): string => el.querySelector(selector)?.textContent?.trim() ?? '';
  const answer = (sure: boolean): void => { dialog.open.and.returnValue({ afterClosed: () => of(sure) } as never); };
  const question = (): string => (dialog.open.calls.mostRecent().args[1]!.data as { message: string }).message;

  it('names the versions, the oldest first, and this manager', () => {
    expect(text('.versions')).toBe('4.5, 5.2');
    expect(text('.version')).toBe('1.2.3');
    expect(el.querySelector('.system-status')!.getAttribute('href')).toBe('/admin/system-status');
  });

  it('pauses the farm at once, says what that means, and goes back when it fails', () => {
    press('.queue-switch button');
    http.expectOne('/api/queue-settings/pause/').flush({ queue_paused: true });
    fixture.detectChanges();
    expect(text('app-queue-setting .saved')).toBe('Saved');
    expect(text('.paused')).toContain('New renders wait');

    press('.queue-switch button');
    http.expectOne('/api/queue-settings/resume/').flush(null, { status: 500, statusText: 'x' });
    fixture.detectChanges();
    expect(el.querySelector('.queue-switch button')!.getAttribute('aria-checked')).toBe('false');
    expect(text('app-queue-setting .problem')).toContain('could not be saved');
  });

  function typeFolder(folder: string): void {
    const box = el.querySelector('#share-field') as HTMLInputElement;
    box.value = folder;
    box.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    press('app-share-setting .save');
  }

  it('asks before the shared folder changes, keeps a refused text, and shows the saved one', () => {
    answer(false);
    typeFolder('nas/new');
    expect(question()).toContain('on each of them too');
    http.expectNone(SHARE_URL);
    answer(true);
    typeFolder('nas/new');
    http.expectOne(SHARE_URL).flush({ sethlans_share: ['It must start with two backslashes.'] }, { status: 400, statusText: 'x' });
    fixture.detectChanges();
    expect(text('app-share-setting .problem')).toBe('Shared folder: It must start with two backslashes.');
    expect((el.querySelector('#share-field') as HTMLInputElement).value).toBe('nas/new');

    typeFolder('\\\\NAS\\new');
    http.expectOne(SHARE_URL).flush({ sethlans_share: '\\\\nas\\new', warnings: ['Use a full name.'] });
    fixture.detectChanges();
    expect((el.querySelector('#share-field') as HTMLInputElement).value).toBe('\\\\nas\\new');
    expect(text('app-share-setting .warning')).toBe('Use a full name.');
    expect(el.querySelector('app-share-setting .save')).toBeNull();
  });

  it('asks before shutting down and does not promise that it stays off', () => {
    answer(false);
    press('.shut-down');
    expect(question()).toContain('The machines keep running and wait');
    expect(question()).toContain('starts again by itself');
    http.expectNone('/api/system/shutdown/');
    answer(true);
    press('.shut-down');
    http.expectOne('/api/system/shutdown/').flush({ status: 'shutting_down' });
    fixture.detectChanges();
    expect(text('.stopping')).toContain('is shutting down');
    press('.shut-down');
    expect(dialog.open).toHaveBeenCalledTimes(2); // no third question
  });
});
