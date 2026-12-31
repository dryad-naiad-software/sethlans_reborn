// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { HttpErrorResponse } from '@angular/common/http';
import { TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { MAT_DIALOG_DATA, MatDialogRef } from '@angular/material/dialog';
import { of, throwError } from 'rxjs';
import { WorkerService } from '../../core/services/worker.service';
import { RenameWorkerDialogComponent } from './rename-worker-dialog.component';
import { WORKER_UUID, makeWorker } from './worker-cards.fixtures';

describe('RenameWorkerDialogComponent', () => {
  let service: jasmine.SpyObj<WorkerService>;
  let ref: jasmine.SpyObj<MatDialogRef<RenameWorkerDialogComponent>>;

  function create(): RenameWorkerDialogComponent {
    service = jasmine.createSpyObj('WorkerService', ['rename']);
    ref = jasmine.createSpyObj('MatDialogRef', ['close']);
    TestBed.configureTestingModule({
      imports: [RenameWorkerDialogComponent, NoopAnimationsModule],
      providers: [
        { provide: WorkerService, useValue: service },
        { provide: MatDialogRef, useValue: ref },
        { provide: MAT_DIALOG_DATA, useValue: makeWorker({ name: 'old' }) },
      ],
    });
    const fixture = TestBed.createComponent(RenameWorkerDialogComponent);
    fixture.detectChanges();
    return fixture.componentInstance;
  }

  it('WM-NM-7: saves the trimmed name and closes with the worker row', () => {
    const c = create();
    const row = makeWorker({ name: 'Studio A' });
    service.rename.and.returnValue(of(row));
    c.name = ' Studio A ';
    c.save();
    expect(service.rename).toHaveBeenCalledWith(WORKER_UUID, 'Studio A');
    expect(ref.close).toHaveBeenCalledWith(row);
  });

  const failures = [
    { status: 400, detail: 'A worker name has 1 to 63 characters.' },
    { status: 409, detail: 'Another machine already uses this name.' },
  ];
  for (const f of failures) {
    it(`WM-NM-7: a ${f.status} shows the server text and keeps the dialog open`, () => {
      const c = create();
      service.rename.and.returnValue(throwError(() =>
        new HttpErrorResponse({ status: f.status, error: { detail: f.detail } })));
      c.save();
      expect(c.error).toBe(f.detail);
      expect(c.saving).toBeFalse();
      expect(ref.close).not.toHaveBeenCalled();
    });
  }
});
