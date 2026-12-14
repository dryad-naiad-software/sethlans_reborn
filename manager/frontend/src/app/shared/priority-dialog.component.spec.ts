// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { MAT_DIALOG_DATA, MatDialogRef } from '@angular/material/dialog';
import { PriorityDialogComponent } from './priority-dialog.component';

describe('PriorityDialogComponent (PR-7)', () => {
  let fixture: ComponentFixture<PriorityDialogComponent>;
  let close: jasmine.Spy;

  beforeEach(() => {
    close = jasmine.createSpy('close');
    TestBed.configureTestingModule({
      imports: [PriorityDialogComponent, NoopAnimationsModule],
      providers: [
        { provide: MAT_DIALOG_DATA, useValue: { name: 'Shot', current: 2 } },
        { provide: MatDialogRef, useValue: { close, _containerInstance: { _closeInteractionType: 'mouse' } } },
      ],
    });
    fixture = TestBed.createComponent(PriorityDialogComponent);
    fixture.detectChanges();
  });

  function click(label: string): void {
    const buttons: HTMLButtonElement[] = Array.from(fixture.nativeElement.querySelectorAll('button'));
    buttons.find(b => b.textContent?.trim() === label)!.click();
  }

  it('closes with nothing on Cancel (PR-7)', () => {
    click('Cancel');
    expect(close).toHaveBeenCalledOnceWith(null);
  });

  it('closes with the chosen number on Set (PR-7)', () => {
    fixture.componentInstance.control.setValue(3);
    fixture.detectChanges();
    click('Set');
    expect(close).toHaveBeenCalledOnceWith(3);
  });

  it('starts on the current priority (PR-7)', () => {
    expect(fixture.componentInstance.control.value).toBe(2);
  });
});
