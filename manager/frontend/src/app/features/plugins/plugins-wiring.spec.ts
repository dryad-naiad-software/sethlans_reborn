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
import { ADMIN_USER, AuthStub, PERSON_USER } from '../../core/services/auth.fixtures';
import { UNREAL_PLUGIN_URL } from '../../core/services/unreal-plugin.service';
import { ADDON_URL, TOKENS_URL } from './client-token.fixtures';

/** BA-WEB-1, BA-WEB-5: the Plugins nav entry and the three routes, through the real app routes. */
describe('Plugins routes and nav (BA-WEB-1, BA-WEB-5, UP-WEB-1, UP-WEB-2)', () => {
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [
        provideRouter(routes), provideHttpClient(), provideHttpClientTesting(),
        { provide: AuthService, useValue: Object.assign(new AuthStub(ADMIN_USER), { isAuthenticated$: new BehaviorSubject(true) }) },
      ],
    });
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  /** BA-WEB-5: both pages sit under the layout route, behind authGuard. */
  it('puts /plugins, /connect-blender and /connect-unreal under the guarded layout (UP-WEB-2)', () => {
    const layout = routes.find(route => route.path === '' && route.children)!;
    expect(layout.canActivate).toEqual([authGuard]);
    const children = layout.children!.map(route => route.path);
    expect(children).toContain('plugins');
    expect(children).toContain('connect-blender');
    expect(children).toContain('connect-unreal');
  });

  /** BA-WEB-1, BA-WEB-2, UP-WEB-1: the "Plugins" nav entry points at /plugins, which shows the Blender and Unreal sections. */
  it('opens the Plugins page from the nav entry', async () => {
    const harness = await RouterTestingHarness.create('/plugins');
    http.expectOne(ADDON_URL).flush('');
    http.expectOne(UNREAL_PLUGIN_URL).flush({ version: '0.2.0', engines: [] });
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
    // UP-WEB-1: the Unreal section sits beside it.
    expect(el.querySelector('app-unreal-plugin-section h2')?.textContent).toBe('Unreal Engine plugin');
  });

  /** BA-WEB-3, UP-WEB-2: each connect route gives the Connect page its kind through route data. */
  for (const [kind, url, title] of [
    ['blender', '/connect-blender', 'Connect Blender'],
    ['unreal', '/connect-unreal', 'Connect Unreal'],
  ]) {
    it(`opens "${title}" at ${url} for the ${kind} kind`, async () => {
      const harness = await RouterTestingHarness.create(url);
      http.expectOne(TOKENS_URL).flush([]);
      harness.detectChanges();
      const el = harness.fixture.nativeElement as HTMLElement;

      expect(el.querySelector('h1')?.textContent?.trim()).toBe(title);
      expect(el.querySelector('a.download')).toBeNull();
    });
  }

  it('UR-WEB-6: without the Unreal tick the Plugins page says so and does not ask unreal-plugin/', async () => {
    (TestBed.inject(AuthService) as unknown as AuthStub).user = PERSON_USER;
    const harness = await RouterTestingHarness.create('/plugins');
    http.expectOne(ADDON_URL).flush('');
    http.expectNone(UNREAL_PLUGIN_URL);
    harness.detectChanges();
    const el = harness.fixture.nativeElement as HTMLElement;
    expect(el.querySelector('app-unreal-plugin-section')).toBeNull();
    expect(el.querySelector('.unreal-off')?.textContent).toContain('Unreal is not turned on for your account');
  });
});
