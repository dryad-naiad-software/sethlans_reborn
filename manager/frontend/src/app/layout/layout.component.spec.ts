// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Router, provideRouter } from '@angular/router';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { AuthService, UserInfo } from '../core/services/auth.service';
import { NotificationService } from '../core/services/notification.service';
import { ViewportService } from '../core/services/viewport.service';
import { LayoutComponent } from './layout.component';

@Component({ template: '' })
class EmptyPage {}

function user(over: Partial<UserInfo> = {}): UserInfo {
  return { username: 'ana', is_admin: false, may_send_unreal: false, must_change_password: false, ...over };
}

describe('LayoutComponent menu (UR-WEB-1)', () => {
  let fixture: ComponentFixture<LayoutComponent>;
  let http: HttpTestingController;
  let notifications: jasmine.SpyObj<NotificationService>;

  const wide = signal(true);
  const phone = signal(false);

  function setup(width: 'wide' | 'middle' | 'phone' = 'wide'): void {
    wide.set(width === 'wide');
    phone.set(width === 'phone');
    notifications = jasmine.createSpyObj('NotificationService', ['start', 'stop']);
    (notifications as unknown as { unread: unknown }).unread = signal(0);
    TestBed.configureTestingModule({
      imports: [LayoutComponent, NoopAnimationsModule],
      providers: [
        provideHttpClient(), provideHttpClientTesting(), provideRouter([{ path: '**', component: EmptyPage }]),
        { provide: NotificationService, useValue: notifications },
        { provide: ViewportService, useValue: { wide, phone } },
      ],
    });
    http = TestBed.inject(HttpTestingController);
  }

  function signIn(current: UserInfo): void {
    TestBed.inject(AuthService).getCurrentUser().subscribe();
    http.expectOne('/api/auth/user/').flush(current);
  }

  const items = (): string[] =>
    Array.from((fixture.nativeElement as HTMLElement).querySelectorAll('nav a'))
      .map(a => a.textContent?.trim() ?? '');

  const find = (selector: string): HTMLElement | null => (fixture.nativeElement as HTMLElement).querySelector(selector);

  function show(current: UserInfo): void {
    signIn(current);
    fixture = TestBed.createComponent(LayoutComponent);
    fixture.detectChanges();
  }

  it('UR-WEB-1: a person sees no Machines or Settings entry and no bell', () => {
    setup();
    signIn(user());
    fixture = TestBed.createComponent(LayoutComponent);
    fixture.detectChanges();
    expect(items().some(t => t.includes('Home'))).toBe(true);
    expect(items().some(t => t.includes('Machines'))).toBe(false);
    expect(items().some(t => t.includes('Settings'))).toBe(false);
    expect(items().some(t => t.includes('Users'))).toBe(false);
    expect(notifications.start).not.toHaveBeenCalled();
  });

  it('UR-WEB-1: an admin sees Machines and Settings and the bell starts', () => {
    setup();
    signIn(user({ is_admin: true }));
    fixture = TestBed.createComponent(LayoutComponent);
    fixture.detectChanges();
    expect(items().some(t => t.includes('Machines'))).toBe(true);
    expect(items().some(t => t.includes('Settings'))).toBe(true);
    expect(items().some(t => t.includes('Users'))).toBe(true);
    expect(notifications.start).toHaveBeenCalled();
  });

  it('UR-WEB-1: the menu follows a reload of auth/user/ live (admin loses the role)', () => {
    setup();
    signIn(user({ is_admin: true }));
    fixture = TestBed.createComponent(LayoutComponent);
    fixture.detectChanges();
    expect(items().some(t => t.includes('Machines'))).toBe(true);
    signIn(user({ is_admin: false }));
    fixture.detectChanges();
    expect(items().some(t => t.includes('Machines'))).toBe(false);
    expect(notifications.stop).toHaveBeenCalled();
  });

  it('UR-WEB-4: while the password must change the menu offers only the account (#856)', () => {
    setup();
    signIn(user({ must_change_password: true }));
    fixture = TestBed.createComponent(LayoutComponent);
    fixture.detectChanges();
    expect(items().filter(t => t !== '')).toEqual(['Account']); // the logo, a picture, has no text
    expect(find('a.logo')).toBeNull(); // Home is out of reach, so the logo is only a picture
    expect(find('.logo img')).not.toBeNull();
    expect(find('.sign-out')).not.toBeNull();
    expect(find('app-theme-switch')).not.toBeNull();
  });

  it('names the menu and marks the open page for screen readers (#856)', async () => {
    setup();
    show(user());
    await TestBed.inject(Router).navigateByUrl('/projects');
    fixture.detectChanges();
    expect(find('nav')?.getAttribute('aria-label')).toBe('Main');
    const current = (fixture.nativeElement as HTMLElement).querySelectorAll('[aria-current="page"]');
    expect(Array.from(current).map(a => a.textContent?.trim())).toEqual(['Projects']);
  });

  it('lists the pages of an admin and marks only the open one, also below Settings (#883)', async () => {
    setup();
    show(user({ is_admin: true }));
    expect(items().filter(t => ['Machines', 'Users', 'Blender versions', 'History', 'Logs', 'Settings'].includes(t)))
      .toEqual(['Machines', 'Users', 'Blender versions', 'History', 'Logs', 'Settings']);
    await TestBed.inject(Router).navigateByUrl('/settings/blender');
    fixture.detectChanges();
    const current = (fixture.nativeElement as HTMLElement).querySelectorAll('[aria-current="page"]');
    expect(Array.from(current).map(a => a.textContent?.trim())).toEqual(['Blender versions']);
  });

  it('#902: a page that is reached through Plugins or Settings marks that entry', async () => {
    setup();
    show(user({ is_admin: true }));
    for (const [url, entry] of [['/connect-blender', 'Plugins'], ['/connect-unreal?x=1', 'Plugins'], ['/admin/system-status', 'Settings']]) {
      await TestBed.inject(Router).navigateByUrl(url);
      fixture.detectChanges();
      const current = (fixture.nativeElement as HTMLElement).querySelectorAll('[aria-current="page"]');
      expect(Array.from(current).map(a => a.textContent?.trim())).withContext(url).toEqual([entry]);
    }
  });

  it('leads the keyboard past the menu to the page (#856)', () => {
    setup();
    show(user());
    document.body.appendChild(fixture.nativeElement);
    find('.skip-link')?.click();
    expect(document.activeElement).toBe(find('main'));
  });

  (['wide', 'middle', 'phone'] as const).forEach(width => {
    it(`offers "New project" in the menu only on a phone, here: ${width} (#856)`, () => {
      setup(width);
      show(user());
      expect(items().includes('New project')).toBe(width === 'phone');
    });
  });

  it('keeps asking for alerts when the window changes between narrow and wide (#856)', () => {
    setup('middle');
    show(user({ is_admin: true }));
    let asking = false;
    notifications.start.and.callFake(() => { asking = true; });
    notifications.stop.and.callFake(() => { asking = false; });
    for (const [isWide, place] of [[true, 'nav'], [false, 'header']] as const) {
      wide.set(isWide);
      fixture.detectChanges();
      expect(asking).withContext(place).toBeTrue();
      expect(fixture.nativeElement.querySelectorAll('app-notification-bell').length).toBe(1);
      expect(find(`${place} app-notification-bell`)).not.toBeNull();
    }
  });

  it('closes the menu of a narrow window on navigation, also to the page already open (#856)', async () => {
    setup('phone');
    show(user());
    const router = TestBed.inject(Router);
    const button = find('.menu-btn') as HTMLElement;
    for (const url of ['/plugins', '/plugins']) {
      button.click();
      fixture.detectChanges();
      expect(button.getAttribute('aria-expanded')).toBe('true');
      await router.navigateByUrl(url);
      fixture.detectChanges();
      expect(button.getAttribute('aria-expanded')).toBe('false');
    }
  });
});
