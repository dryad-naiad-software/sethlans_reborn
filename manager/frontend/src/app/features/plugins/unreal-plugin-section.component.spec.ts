// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { UNREAL_PLUGIN_URL, UnrealPluginList } from '../../core/services/unreal-plugin.service';
import { UnrealPluginSectionComponent } from './unreal-plugin-section.component';
import { formatSize } from './plugins-text.util';

const STEPS = 'Close the Unreal editor. Unzip the folder SethlansUnreal into <UE_5.8>/Engine/Plugins/Marketplace/ '
  + "(every project; may need administrator rights) or into your project's Plugins folder (that project only; "
  + 'Sethlans never sends it to the farm). Start the editor; the plugin is on by default. A project that turns '
  + 'engine plugins off by default (DisableEnginePluginsByDefault in its .uproject) needs the project-level '
  + 'install. Open Tools > Sethlans. If the editor says engine modules cannot be compiled after an engine-wide '
  + 'install, delete the SethlansUnreal folder again: the zip does not match this engine (another hotfix, or '
  + "another OS's zip).";
const SHA = 'ab'.repeat(32);
const LIST: UnrealPluginList = {
  version: '0.2.0',
  engines: [{
    engine: '5.8',
    builds: [
      { os: 'windows', platform: 'Win64', ready: true, reason: null, file_name: 'a.zip', size: 1536, sha256: SHA },
      { os: 'linux', platform: 'Linux', ready: false, reason: 'not_built', file_name: null, size: null, sha256: null },
    ],
  }],
};

/** UP-WEB-1, UP-WEB-3: the Unreal section of the Plugins page. */
describe('UnrealPluginSectionComponent (UP-WEB-1)', () => {
  let fixture: ComponentFixture<UnrealPluginSectionComponent>;
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      imports: [UnrealPluginSectionComponent],
      providers: [provideHttpClient(), provideHttpClientTesting(), provideRouter([])],
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(UnrealPluginSectionComponent);
    fixture.detectChanges();
  });

  afterEach(() => http.verify());

  function answer(...args: [unknown, { status: number; statusText: string }?]): HTMLElement {
    const req = http.expectOne(UNREAL_PLUGIN_URL);
    expect(req.request.method).toBe('GET');
    req.flush(...(args as [object]));
    fixture.detectChanges();
    return fixture.nativeElement;
  }

  /** UP-WEB-1: "Version: …" while the list loads. */
  it('shows the loading version first', () => {
    expect(fixture.nativeElement.querySelector('.version').textContent.trim()).toBe('Version: …');
    answer(LIST);
  });

  /** UP-WEB-1: a ready row is a plain download link with size and SHA-256; a not-built row has none. */
  it('shows a ready row with a plain download link and a not-built row without one', () => {
    const el = answer(LIST);

    expect(el.querySelector('.version')?.textContent?.trim()).toBe('Version: 0.2.0');
    expect(el.querySelector('h3')?.textContent).toBe('Unreal Engine 5.8');
    const rows = el.querySelectorAll('.build');
    expect(rows[0].querySelector('.os')?.textContent).toBe('Windows');
    const link = rows[0].querySelector<HTMLAnchorElement>('a.download')!;
    expect(link.getAttribute('href')).toBe('/api/unreal-plugin/5.8/windows/');
    expect(link.hasAttribute('download')).toBeTrue();
    expect(rows[0].querySelector('.size')?.textContent).toBe('1.5 KiB');
    expect(rows[0].querySelector('.sha256')?.textContent).toBe(SHA);
    expect(rows[1].querySelector('.os')?.textContent).toBe('Linux');
    expect(rows[1].querySelector('.not-built')?.textContent).toBe('Not built for this manager version yet.');
    expect(rows[1].querySelector('a')).toBeNull();
  });

  /** UP-WEB-1: the install steps and the Connect Unreal link are there. */
  it('shows the install steps and links to /connect-unreal', () => {
    const el = answer(LIST);

    expect(el.querySelector('.steps')!.textContent!.replace(/\s+/g, ' ').trim()).toBe(STEPS);
    expect(el.querySelector('a.connect-link')?.getAttribute('href')).toBe('/connect-unreal');
    expect(el.querySelector('a.connect-link')?.textContent).toContain('Connect Unreal');
  });

  /** UP-WEB-1: 503 means that the plugin is not part of this install; anything else may be asked again. */
  it('shows the unavailable text on a 503', () => {
    const el = answer({ detail: 'not part of this install' }, { status: 503, statusText: 'Error' });
    expect(el.querySelector('.version')?.textContent?.trim()).toBe('The Unreal plugin is not available on this manager.');
    expect(el.querySelectorAll('.build, .try-again').length).toBe(0);
  });

  it('#902: says that it could not be read on another failure and reads it again on request', () => {
    const el = answer({}, { status: 500, statusText: 'Error' });
    expect(el.querySelector('.version')?.textContent?.trim()).toBe('The Unreal plugin could not be read.');
    el.querySelector<HTMLButtonElement>('.try-again')!.click();
    answer(LIST);
    expect(el.querySelector('.version')?.textContent?.trim()).toBe('Version: 0.2.0');
    expect(el.querySelector('.try-again')).toBeNull();
  });
});

/** UP-WEB-1: the size text of a ready row. */
describe('formatSize (UP-WEB-1)', () => {
  it('gives B, KiB and MiB', () => {
    expect(formatSize(1023)).toBe('1023 B');
    expect(formatSize(1024)).toBe('1.0 KiB');
    expect(formatSize(3 * 1024 * 1024 + 524288)).toBe('3.5 MiB');
  });
});
