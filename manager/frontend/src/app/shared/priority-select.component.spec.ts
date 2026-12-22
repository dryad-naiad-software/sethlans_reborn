// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { FormControl } from '@angular/forms';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { JobPriority } from '../core/services/priority.util';
import { PrioritySelectComponent } from './priority-select.component';
import { AuthService } from '../core/services/auth.service';
import { AuthStub, PERSON_USER } from '../core/services/auth.fixtures';

describe('PrioritySelectComponent (PR-7)', () => {
  let fixture: ComponentFixture<PrioritySelectComponent>;
  let control: FormControl<JobPriority>;
  let auth: AuthStub;

  beforeEach(() => {
    TestBed.configureTestingModule({ imports: [PrioritySelectComponent, NoopAnimationsModule], providers: [{ provide: AuthService, useValue: (auth = new AuthStub()) }] });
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

  function optionLabels(): string[] {
    fixture.nativeElement.querySelector('.mat-mdc-select-trigger').click();
    fixture.detectChanges();
    return Array.from(document.querySelectorAll('mat-option'), o => o.textContent!.trim());
  }

  it('UR-WEB-6: a person is offered only Low and Normal', () => {
    auth.user = PERSON_USER;
    fixture.detectChanges();
    expect(optionLabels()).toEqual(['Low', 'Normal']);
  });
});
