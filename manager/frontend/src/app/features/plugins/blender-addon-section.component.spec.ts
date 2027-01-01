// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { BlenderAddonSectionComponent } from './blender-addon-section.component';
import { ADDON_URL } from './client-token.fixtures';

interface HeadCase {
  name: string;
  flush: [string, { status?: number; statusText?: string; headers?: Record<string, string> }];
  text: string;
  link: boolean;
}

/** BA-WEB-2: the add-on's version, download and Connect Blender link on the Plugins page. */
describe('BlenderAddonSectionComponent (BA-WEB-2)', () => {
  let fixture: ComponentFixture<BlenderAddonSectionComponent>;
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      imports: [BlenderAddonSectionComponent],
      providers: [provideHttpClient(), provideHttpClientTesting(), provideRouter([])],
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(BlenderAddonSectionComponent);
    fixture.detectChanges();
  });

  afterEach(() => http.verify());

  /** Answers the section's one `HEAD /api/blender-addon/` and re-renders. */
  function answerHead(...[body, opts]: HeadCase['flush']): HTMLElement {
    const req = http.expectOne(ADDON_URL);
    expect(req.request.method).toBe('HEAD');
    req.flush(body, opts);
    fixture.detectChanges();
    return fixture.nativeElement;
  }

  /**
   * BA-WEB-2, BA-MGR-9: the version is read from the download's file name with
   * HEAD; the plain Download link is offered only once the manager named a version.
   */
  const cases: HeadCase[] = [
    {
      name: 'a sethlans-<version>.zip file name',
      flush: ['', { headers: { 'Content-Disposition': 'attachment; filename="sethlans-1.4.0.zip"' } }],
      text: 'Version: 1.4.0', link: true,
    },
    { name: 'no file name', flush: ['', {}], text: 'Version: unknown', link: false },
    {
      name: 'a 503 refusal',
      flush: ['{"detail": "The Blender add-on is not part of this install."}',
        { status: 503, statusText: 'Service Unavailable' }],
      text: 'The add-on is not available on this manager.', link: false,
    },
  ];
  for (const c of cases) {
    it(`shows "${c.text}" ${c.link ? 'and' : 'and no'} Download link for a HEAD answer with ${c.name}`, () => {
      const el = answerHead(...c.flush);

      expect(el.querySelector('.version')?.textContent?.trim()).toBe(c.text);
      const link = el.querySelector<HTMLAnchorElement>('a.download');
      expect(link !== null).toBe(c.link);
      if (link) {
        // A plain link the browser saves: the URL itself, the download attribute, no click handler.
        expect(link.getAttribute('href')).toBe(ADDON_URL);
        expect(link.hasAttribute('download')).toBeTrue();
      }
    });
  }

  it('#902: another failure is not "not available"; it can be asked again', () => {
    const el = answerHead('', { status: 500, statusText: 'Server Error' });
    expect(el.querySelector('.version')?.textContent?.trim()).toBe('The add-on could not be read.');
    el.querySelector<HTMLButtonElement>('.try-again')!.click();
    answerHead('', { headers: { 'Content-Disposition': 'attachment; filename="sethlans-1.4.0.zip"' } });
    expect(el.querySelector('.version')?.textContent?.trim()).toBe('Version: 1.4.0');
    expect(el.querySelector('.try-again')).toBeNull();
  });

  /** BA-WEB-1, BA-WEB-2: the section links to the Connect Blender page and makes no code itself. */
  it('links to /connect-blender and has no Get a code button', () => {
    const el = answerHead('', { headers: { 'Content-Disposition': 'attachment; filename="sethlans-1.4.0.zip"' } });

    const connect = el.querySelector<HTMLAnchorElement>('a.connect-link');
    expect(connect?.getAttribute('href')).toBe('/connect-blender');
    expect(connect?.textContent).toContain('Connect Blender');
    expect(el.querySelectorAll('button').length).toBe(0);
    expect(el.textContent).not.toContain('Get a code');
  });
});
