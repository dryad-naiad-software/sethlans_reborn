// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { provideRouter } from '@angular/router';
import { MatSnackBar } from '@angular/material/snack-bar';
import { of, throwError } from 'rxjs';
import { AuthService } from '../core/services/auth.service';
import { AdminNotification, NotificationService } from '../core/services/notification.service';
import { safeLink } from '../core/services/alert-text.util';
import { NotificationBellComponent } from './notification-bell.component';

function alert(over: Partial<AdminNotification> = {}): AdminNotification {
  return {
    id: 1, kind: 'worker_offline', message: 'x', worker_name: 'studio', previous_name: null,
    link: '/workers/abc', worker_uuid: null, user_name: '', created_at: '2026-12-13T10:00:00Z',
    acknowledged_at: null, acknowledged: false, ...over,
  };
}

describe('NotificationBellComponent', () => {
  let service: jasmine.SpyObj<NotificationService> & { unread: ReturnType<typeof signal<number>> };
  let fixture: ComponentFixture<NotificationBellComponent>;
  let snack: jasmine.SpyObj<MatSnackBar>;

  async function render(items: AdminNotification[], isAdmin = true): Promise<void> {
    service = jasmine.createSpyObj('NotificationService',
      ['start', 'stop', 'latest', 'refresh', 'acknowledge', 'acknowledgeAll', 'clearAll']) as never;
    (service as { unread: unknown }).unread = signal(2);
    service.latest.and.returnValue(of(items));
    service.acknowledgeAll.and.returnValue(of({ acknowledged: 1 }));
    service.clearAll.and.returnValue(of({ deleted: 1 }));
    service.acknowledge.and.returnValue(of(alert()));
    snack = jasmine.createSpyObj('MatSnackBar', ['open']);
    await TestBed.configureTestingModule({
      imports: [NotificationBellComponent, NoopAnimationsModule],
      providers: [
        provideRouter([]),
        { provide: MatSnackBar, useValue: snack },
        { provide: NotificationService, useValue: service },
        { provide: AuthService, useValue: { user: { username: 'admin', is_admin: isAdmin } } },
      ],
    }).compileComponents();
    fixture = TestBed.createComponent(NotificationBellComponent);
    fixture.detectChanges();
  }

  const open = (): void => {
    (fixture.nativeElement.querySelector('.bell-btn') as HTMLButtonElement).click();
    fixture.detectChanges();
  };
  const overlay = (): HTMLElement => document.querySelector('.cdk-overlay-container') as HTMLElement;

  it('WM-AL-5: shows the unread count and starts the polling', async () => {
    await render([]);
    expect(fixture.nativeElement.querySelector('.unread-count').textContent.trim()).toBe('2');
    expect(service.start).toHaveBeenCalled();
  });

  it('WM-AL-5: a non-admin gets no bell and no polling', async () => {
    await render([], false);
    expect(fixture.nativeElement.querySelector('.bell-btn')).toBeNull();
    expect(service.start).not.toHaveBeenCalled();
  });

  it('WM-AL-5: stops the polling when destroyed', async () => {
    await render([]);
    fixture.destroy();
    expect(service.stop).toHaveBeenCalled();
  });

  it('WM-AL-5, security: the name is its own bold element and markup in it stays text', async () => {
    await render([alert({ worker_name: '<img src=x onerror=alert(1)>' })]);
    open();
    const name = overlay().querySelector('strong.alert-name') as HTMLElement;
    expect(name.textContent).toBe('<img src=x onerror=alert(1)>');
    expect(overlay().querySelector('img')).toBeNull();
    expect(overlay().querySelector('a.alert-item')!.getAttribute('href')).toBe('/workers/abc');
  });

  it('WM-AL-5: a rename alert shows the old and the new name each in bold', async () => {
    await render([alert({ kind: 'worker_renamed', previous_name: 'old', worker_name: 'new' })]);
    open();
    expect(overlay().querySelector('strong.alert-old-name')!.textContent).toBe('old');
    expect(overlay().querySelector('strong.alert-name')!.textContent).toBe('new');
  });

  it('UR-WEB-5: a sign-up shows "<name> asks for an account" with the name in bold and links to /users', async () => {
    await render([alert({ kind: 'user_pending', user_name: 'newbie', link: '/users' })]);
    open();
    const item = overlay().querySelector('a.alert-item') as HTMLElement;
    expect(item.querySelector('strong.alert-name')!.textContent).toBe('newbie');
    expect(item.textContent).toContain('asks for an account');
    expect(item.getAttribute('href')).toBe('/users');
  });

  it('many wrong codes at sign-in show the name in bold, what happened, and link to /users', async () => {
    await render([alert({ kind: 'sign_in_guessing', worker_name: '', user_name: '<b>sam</b>', link: '/users' })]);
    open();
    const item = overlay().querySelector('a.alert-item') as HTMLElement;
    expect(item.querySelector('strong.alert-name')!.textContent).toBe('<b>sam</b>');
    expect(item.textContent).toContain('<b>sam</b>: many wrong codes after the right password');
    expect(item.getAttribute('href')).toBe('/users');
  });

  it('#932: a full disk and a replaced certificate show the sentence of the manager and their link', async () => {
    await render([
      alert({ kind: 'disk_low', worker_name: '', message: 'The disk with the scenes is nearly full.', link: '/projects' }),
      alert({ id: 2, kind: 'certificate_changed', worker_name: '', message: 'Another certificate.', link: '/workers' }),
    ]);
    open();
    const items = Array.from(overlay().querySelectorAll('a.alert-item'));
    expect(items[0].textContent).toContain('The disk with the scenes is nearly full.');
    expect(items[1].textContent).toContain('Another certificate.');
    expect(items.map(item => item.getAttribute('href'))).toEqual(['/projects', '/workers']);
  });

  it('WM-AL-5: Mark all read and Clear all call the API', async () => {
    await render([alert()]);
    open();
    (overlay().querySelector('.mark-read-btn') as HTMLButtonElement).click();
    expect(service.acknowledgeAll).toHaveBeenCalled();
    (overlay().querySelector('.clear-btn') as HTMLButtonElement).click();
    expect(service.clearAll).toHaveBeenCalled();
  });

  it('WM-AL-5: Mark all read and Clear all are menu items, reachable by keyboard', async () => {
    await render([alert()]);
    open();
    expect(overlay().querySelector('button[mat-menu-item].mark-read-btn')).not.toBeNull();
    expect(overlay().querySelector('button[mat-menu-item].clear-btn')).not.toBeNull();
  });

  it('WM-AL-5: a failed Clear all says so', async () => {
    await render([alert()]);
    service.clearAll.and.returnValue(throwError(() => new Error('500')));
    open();
    (overlay().querySelector('.clear-btn') as HTMLButtonElement).click();
    expect(snack.open).toHaveBeenCalled();
  });

  it('WM-AL-5: a failed load says so', async () => {
    await render([]);
    service.latest.and.returnValue(throwError(() => new Error('500')));
    open();
    expect(snack.open).toHaveBeenCalled();
  });

  it('WM-AL-5: only an in-app path is used as a link', () => {
    expect(safeLink('/workers/x')).toBe('/workers/x');
    expect(safeLink('//evil.example')).toBe('/workers');
    expect(safeLink('https://evil.example')).toBe('/workers');
  });
});
