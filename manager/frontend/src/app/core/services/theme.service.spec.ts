// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { DOCUMENT } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { THEME_KEY, ThemeService } from './theme.service';

describe('ThemeService (#856)', () => {
  let page: { documentElement: { style: { colorScheme: string } }; defaultView: { localStorage: Storage } };
  let storage: jasmine.SpyObj<Storage>;

  function service(kept: string | null): ThemeService {
    storage = jasmine.createSpyObj<Storage>('Storage', ['getItem', 'setItem']);
    storage.getItem.withArgs(THEME_KEY).and.returnValue(kept);
    page = { documentElement: { style: { colorScheme: '' } }, defaultView: { localStorage: storage } };
    TestBed.configureTestingModule({ providers: [ThemeService, { provide: DOCUMENT, useValue: page }] });
    return TestBed.inject(ThemeService);
  }

  ([[null, 'system'], ['light', 'light'], ['dark', 'dark'], ['system', 'system'], ['purple', 'system']] as const)
    .forEach(([kept, choice]) => {
      it(`reads the kept value ${kept} as ${choice}`, () => {
        expect(service(kept).choice()).toBe(choice);
      });
    });

  it('applies and keeps a choice; System gives the page back to the system', () => {
    const theme = service(null);
    theme.choose('dark');
    expect(theme.choice()).toBe('dark');
    expect(page.documentElement.style.colorScheme).toBe('dark');
    expect(storage.setItem).toHaveBeenCalledWith(THEME_KEY, 'dark');
    theme.choose('system');
    expect(page.documentElement.style.colorScheme).toBe('');
  });

  it('works in a browser that refuses storage', () => {
    const theme = service(null);
    Object.defineProperty(page.defaultView, 'localStorage', { get: () => { throw new Error('refused'); } });
    expect(() => theme.choose('light')).not.toThrow();
    expect(page.documentElement.style.colorScheme).toBe('light');
    TestBed.resetTestingModule();
    TestBed.configureTestingModule({ providers: [{ provide: DOCUMENT, useValue: page }] });
    expect(TestBed.inject(ThemeService).choice()).toBe('system');
  });
});
