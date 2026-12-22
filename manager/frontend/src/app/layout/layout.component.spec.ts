// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { AuthService, UserInfo } from '../core/services/auth.service';
import { NotificationService } from '../core/services/notification.service';
import { LayoutComponent } from './layout.component';

function user(over: Partial<UserInfo> = {}): UserInfo {
  return { username: 'ana', is_admin: false, may_send_unreal: false, must_change_password: false, ...over };
}

describe('LayoutComponent menu (UR-WEB-1)', () => {
  let fixture: ComponentFixture<LayoutComponent>;
  let http: HttpTestingController;
  let notifications: jasmine.SpyObj<NotificationService>;

  function setup(): void {
    notifications = jasmine.createSpyObj('NotificationService', ['start', 'stop']);
    (notifications as unknown as { unread: unknown }).unread = signal(0);
    TestBed.configureTestingModule({
      imports: [LayoutComponent, NoopAnimationsModule],
      providers: [
        provideHttpClient(), provideHttpClientTesting(), provideRouter([]),
        { provide: NotificationService, useValue: notifications },
      ],
    });
    http = TestBed.inject(HttpTestingController);
  }

  function signIn(current: UserInfo): void {
    TestBed.inject(AuthService).getCurrentUser().subscribe();
    http.expectOne('/api/auth/user/').flush(current);
  }

  const items = (): string[] =>
    Array.from((fixture.nativeElement as HTMLElement).querySelectorAll('mat-nav-list a'))
      .map(a => a.textContent?.trim() ?? '');

  it('UR-WEB-1: a person sees no Workers or Settings entry and no bell', () => {
    setup();
    signIn(user());
    fixture = TestBed.createComponent(LayoutComponent);
    fixture.detectChanges();
    expect(items().some(t => t.includes('Dashboard'))).toBe(true);
    expect(items().some(t => t.includes('Workers'))).toBe(false);
    expect(items().some(t => t.includes('Settings'))).toBe(false);
    expect(items().some(t => t.includes('Users'))).toBe(false);
    expect(notifications.start).not.toHaveBeenCalled();
  });

  it('UR-WEB-1: an admin sees Workers and Settings and the bell starts', () => {
    setup();
    signIn(user({ is_admin: true }));
    fixture = TestBed.createComponent(LayoutComponent);
    fixture.detectChanges();
    expect(items().some(t => t.includes('Workers'))).toBe(true);
    expect(items().some(t => t.includes('Settings'))).toBe(true);
    expect(items().some(t => t.includes('Users'))).toBe(true);
    expect(notifications.start).toHaveBeenCalled();
  });

  it('UR-WEB-1: the menu follows a reload of auth/user/ live (admin loses the role)', () => {
    setup();
    signIn(user({ is_admin: true }));
    fixture = TestBed.createComponent(LayoutComponent);
    fixture.detectChanges();
    expect(items().some(t => t.includes('Workers'))).toBe(true);
    signIn(user({ is_admin: false }));
    fixture.detectChanges();
    expect(items().some(t => t.includes('Workers'))).toBe(false);
    expect(notifications.stop).toHaveBeenCalled();
  });

  it('UR-WEB-4: while the password must change the menu offers no pages', () => {
    setup();
    signIn(user({ must_change_password: true }));
    fixture = TestBed.createComponent(LayoutComponent);
    fixture.detectChanges();
    expect(items()).toEqual([]);
  });
});
