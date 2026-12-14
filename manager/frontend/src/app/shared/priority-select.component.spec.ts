// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { FormControl } from '@angular/forms';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { JobPriority } from '../core/services/priority.util';
import { PrioritySelectComponent } from './priority-select.component';

describe('PrioritySelectComponent (PR-7)', () => {
  let fixture: ComponentFixture<PrioritySelectComponent>;
  let control: FormControl<JobPriority>;

  beforeEach(() => {
    TestBed.configureTestingModule({ imports: [PrioritySelectComponent, NoopAnimationsModule] });
    fixture = TestBed.createComponent(PrioritySelectComponent);
    control = new FormControl<JobPriority>(1, { nonNullable: true });
    fixture.componentInstance.control = control;
    fixture.detectChanges();
  });

  it('writes the choice to the control (PR-7)', () => {
    fixture.nativeElement.querySelector('.mat-mdc-select-trigger').click();
    fixture.detectChanges();
    (document.querySelectorAll('mat-option')[3] as HTMLElement).click();
    expect(control.value).toBe(3);
  });
});
