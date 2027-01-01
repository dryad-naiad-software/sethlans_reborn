// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { setupForm } from '../setup.fixtures';
import { SetupForm, SetupMode } from '../setup.types';
import { SetupMoreSettingsComponent } from './setup-more-settings.component';

describe('SetupMoreSettingsComponent (#936)', () => {
  let fixture: ComponentFixture<SetupMoreSettingsComponent>;
  let form: SetupForm;

  beforeEach(() => {
    TestBed.configureTestingModule({ imports: [SetupMoreSettingsComponent, NoopAnimationsModule] });
    fixture = TestBed.createComponent(SetupMoreSettingsComponent);
    form = setupForm();
    fixture.componentRef.setInput('form', form);
    fixture.componentRef.setInput('proposed', { workerName: form.worker.name, dataPath: form.data_folder.path });
  });

  const text = (selector: string): string =>
    (fixture.nativeElement.querySelector(selector)?.textContent ?? '').replace(/\s+/g, ' ').trim();

  const modes: { mode: SetupMode; line: string; headings: string[] }[] = [
    { mode: 'manager_worker', line: "where files are kept, this computer's name, network, database",
      headings: ['Files', 'This computer', 'Network', 'Database'] },
    { mode: 'manager', line: 'where files are kept, network, database', headings: ['Files', 'Network', 'Database'] },
    { mode: 'worker', line: "where files are kept, this computer's name", headings: ['Files', 'This computer'] },
  ];
  for (const c of modes) {
    it(`is closed, and says and has only what ${c.mode} needs`, () => {
      form.mode = c.mode;
      fixture.detectChanges();
      expect(fixture.nativeElement.querySelector('details').open).toBeFalse();
      expect(text('summary')).toBe(`More settings: ${c.line}`);
      const headings: HTMLElement[] = Array.from(fixture.nativeElement.querySelectorAll('h3'));
      expect(headings.map(heading => heading.textContent)).toEqual(c.headings);
    });
  }

  it('names a changed value while it is closed, and nothing when all is as usual', () => {
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('.unusual')).toBeNull();
    form.server.port = 9000;
    fixture.detectChanges();
    expect(text('.unusual')).toBe('Port: 9000');
    fixture.componentRef.setInput('open', true);
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('.unusual')).toBeNull();
  });

  /** The fields stand in the form of the steps, whose Enter goes on: here it would finish the setup. */
  it('does not finish the setup when Enter is pressed in a field', () => {
    fixture.detectChanges();
    const enter = new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true });
    fixture.nativeElement.querySelector('input').dispatchEvent(enter);
    expect(enter.defaultPrevented).toBeTrue();
  });
});
