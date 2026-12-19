// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { of } from 'rxjs';
import { WorkerVersionComponent } from './worker-version.component';
import { ManagerVersionService } from '../../core/services/manager-version.service';
import { Worker } from '../../core/services/worker.service';
import { makeWorker } from './worker-cards.fixtures';

describe('WorkerVersionComponent', () => {
  let fixture: ComponentFixture<WorkerVersionComponent>;

  function show(overrides: Partial<Worker>, managerVersion = '0.2.0'): string {
    TestBed.overrideProvider(ManagerVersionService, { useValue: { version: () => of(managerVersion) } });
    fixture = TestBed.createComponent(WorkerVersionComponent);
    fixture.componentRef.setInput('worker', makeWorker(overrides));
    fixture.detectChanges();
    return (fixture.nativeElement as HTMLElement).textContent!.replace(/\s+/g, ' ').trim();
  }

  beforeEach(() => {
    TestBed.configureTestingModule({
      imports: [WorkerVersionComponent],
      providers: [{ provide: ManagerVersionService, useValue: { version: () => of('0.2.0') } }],
    });
  });

  it('shows only the version when it is the manager\'s (FR-VC-5 same)', () => {
    const text = show({ software_version: '0.2.0', version_status: 'same' });
    expect(text).toBe('Version 0.2.0');
    expect(fixture.nativeElement.querySelector('.version-mark')).toBeNull();
  });

  it('marks a different version with the manager version from health (FR-VC-5 different)', () => {
    const text = show({ software_version: '0.1.0', version_status: 'different' });
    expect(text).toContain('Version 0.1.0');
    expect(text).toContain('Not the manager\'s version (0.2.0)');
  });

  it('leaves out the brackets when the manager version is unknown (FR-VC-5)', () => {
    const text = show({ software_version: '0.1.0', version_status: 'different' }, '');
    expect(text).toContain("Not the manager's version");
    expect(text).not.toContain('(');
  });

  it('says "Version unknown" when the worker sent none (FR-VC-5 unknown)', () => {
    const text = show({ software_version: '', version_status: 'unknown' });
    expect(text).toBe('Version unknown');
    expect(fixture.nativeElement.querySelector('.version-mark')).toBeNull();
  });
});
