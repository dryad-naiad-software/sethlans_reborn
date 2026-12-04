// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Router, provideRouter } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { BehaviorSubject } from 'rxjs';
import { routes } from '../../app.routes';
import { authGuard } from '../../core/guards/auth.guard';
import { AuthService } from '../../core/services/auth.service';
import { ADDON_URL, TOKENS_URL } from './client-token.fixtures';

/** BA-WEB-1, BA-WEB-5: the Plugins nav entry and the two routes, through the real app routes. */
describe('Plugins routes and nav (BA-WEB-1, BA-WEB-5)', () => {
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [
        provideRouter(routes), provideHttpClient(), provideHttpClientTesting(),
        { provide: AuthService, useValue: { isAuthenticated$: new BehaviorSubject(true), user: null } },
      ],
    });
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  /** BA-WEB-5: both pages sit under the layout route, behind authGuard. */
  it('puts /plugins and /connect-blender under the guarded layout', () => {
    const layout = routes.find(route => route.path === '' && route.children)!;
    expect(layout.canActivate).toEqual([authGuard]);
    const children = layout.children!.map(route => route.path);
    expect(children).toContain('plugins');
    expect(children).toContain('connect-blender');
  });

  /** BA-WEB-1, BA-WEB-2: the "Plugins" nav entry points at /plugins, which shows the Blender section. */
  it('opens the Plugins page from the nav entry', async () => {
    const harness = await RouterTestingHarness.create('/plugins');
    http.expectOne(ADDON_URL).flush('');
    harness.detectChanges();
    const el = harness.fixture.nativeElement as HTMLElement;

    const entry = Array.from(el.querySelectorAll<HTMLAnchorElement>('mat-nav-list a'))
      .find(a => a.textContent?.includes('Plugins'))!;
    expect(entry.getAttribute('href')).toBe('/plugins');
    expect(entry.querySelector('mat-icon')?.textContent?.trim()).toBe('extension');
    expect(entry.classList).toContain('active');
    expect(TestBed.inject(Router).url).toBe('/plugins');
    expect(el.querySelector('h1')?.textContent).toBe('Plugins');
    expect(el.querySelector('app-blender-addon-section h2')?.textContent).toBe('Blender add-on');
  });

  /** BA-WEB-1, BA-WEB-3: /connect-blender gives the Connect page the Blender kind through route data. */
  it('opens the Connect Blender page for the Blender kind', async () => {
    const harness = await RouterTestingHarness.create('/connect-blender');
    http.expectOne(TOKENS_URL).flush([]);
    harness.detectChanges();
    const el = harness.fixture.nativeElement as HTMLElement;

    expect(el.querySelector('h1')?.textContent?.trim()).toBe('Connect Blender');
    expect(el.querySelector('a.download')).toBeNull();
  });
});
