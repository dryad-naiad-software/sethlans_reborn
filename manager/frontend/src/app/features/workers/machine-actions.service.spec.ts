// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { HttpErrorResponse } from '@angular/common/http';
import { TestBed } from '@angular/core/testing';
import { MatDialog } from '@angular/material/dialog';
import { MatSnackBar } from '@angular/material/snack-bar';
import { Subject, of, throwError } from 'rxjs';
import { Worker, WorkerService } from '../../core/services/worker.service';
import { ConfirmDialogData } from '../../shared/confirm-dialog.component';
import { MachineActionsService, MachineChange } from './machine-actions.service';
import { WORKER_UUID, makeWorker } from './worker-cards.fixtures';

type Asked = 'accept' | 'refuse' | 'remove' | 'switchOff' | 'switchOn' | 'speedTest' | 'revokeKey' | 'joinAgain';
type Call = 'accept' | 'remove' | 'disable' | 'enable' | 'rerunBenchmarks' | 'revokeToken' | 'forceReenroll';

describe('MachineActionsService', () => {
  let api: jasmine.SpyObj<WorkerService>;
  let dialog: jasmine.Spy;
  let snack: jasmine.Spy;
  let actions: MachineActionsService;
  let changes: MachineChange[];
  const row = makeWorker({ name: 'after' });

  beforeEach(() => {
    api = jasmine.createSpyObj('WorkerService',
      ['accept', 'remove', 'disable', 'enable', 'rerunBenchmarks', 'revokeToken', 'forceReenroll']);
    dialog = jasmine.createSpy('open');
    snack = jasmine.createSpy('open');
    TestBed.configureTestingModule({ providers: [
      MachineActionsService, { provide: WorkerService, useValue: api },
      { provide: MatDialog, useValue: { open: dialog } }, { provide: MatSnackBar, useValue: { open: snack } },
    ] });
    actions = TestBed.inject(MachineActionsService);
    changes = [];
    actions.changes.subscribe(change => changes.push(change));
    answer(true);
  });

  function answer(value: unknown): void { dialog.and.returnValue({ afterClosed: () => of(value) }); }
  const question = (): ConfirmDialogData => dialog.calls.mostRecent().args[1].data;
  const refusal = (status: number) => throwError(() => new HttpErrorResponse({ status, error: { detail: 'No.' } }));

  const gone: MachineChange = { gone: WORKER_UUID };
  const cases: [Asked, Call, MachineChange, unknown[], RegExp][] = [
    ['accept', 'accept', { row }, [WORKER_UUID, 'ABCD1234'], /Verify code: ABCD1234\. Accept the machine named "studio" only if/],
    ['refuse', 'remove', gone, [WORKER_UUID], /Refuse studio\?/],
    ['remove', 'remove', gone, [WORKER_UUID], /Remove studio\? What it renders goes back to the queue\.$/],
    ['switchOff', 'disable', { row }, [WORKER_UUID], /The computer itself keeps running.*A render running on it stops and goes back to the queue\./],
    ['switchOn', 'enable', { row }, [WORKER_UUID], /Turn on studio for Sethlans/],
    ['speedTest', 'rerunBenchmarks', { reload: true }, [WORKER_UUID], /It takes no Blender renders until the new test passes\./],
    ['revokeKey', 'revokeToken', { reload: true }, [WORKER_UUID], /stops working at once\. When it enrolls again it waits for your approval\./],
    ['joinAgain', 'forceReenroll', { reload: true }, [WORKER_UUID], /stops working at once\. It enrolls again .* waits for your approval/],
  ];
  for (const [action, call, change, args, text] of cases) {
    it(`#878, WM-ADM-1: ${action} asks, calls the server and tells the page`, () => {
      (api[call] as jasmine.Spy).and.returnValue(of(row));
      actions[action](makeWorker({ name: 'studio' }));
      expect(question().message).toMatch(text);
      expect(api[call] as jasmine.Spy).toHaveBeenCalledOnceWith(...args);
      expect(changes).toEqual([change]);
    });

    it(`#878: ${action} does nothing when the question is refused`, () => {
      answer(false);
      actions[action](makeWorker());
      expect(api[call]).not.toHaveBeenCalled();
      expect(changes).toEqual([]);
    });
  }

  it('WM-ID-5: accepts nothing without a code', () => {
    actions.accept(makeWorker({ verify_code: null }));
    expect(dialog).not.toHaveBeenCalled();
  });

  it('WM-ADM-2: says that a machine set up with the manager comes back', () => {
    answer(false);
    actions.remove(makeWorker({ set_up_with_manager: true }));
    expect(question().message).toContain('comes back at the next manager start');
  });

  it('WM-ID-5: a changed code shows the server\'s reason and loads the list again', () => {
    api.accept.and.returnValue(refusal(409));
    actions.accept(makeWorker());
    expect(snack.calls.mostRecent().args[0]).toBe('No.');
    expect(changes).toEqual([{ reload: true }]);
  });

  it('#878: a machine that is gone already counts as removed; another failure changes nothing', () => {
    api.remove.and.returnValue(refusal(404));
    actions.remove(makeWorker());
    expect(changes).toEqual([gone]);
    expect(snack).not.toHaveBeenCalled();
    api.remove.and.returnValue(refusal(500));
    actions.remove(makeWorker());
    expect(changes).toEqual([gone]);
    expect(snack).toHaveBeenCalledTimes(1);
  });

  it('#878: a machine is busy while its call runs, and only that one', () => {
    const call = new Subject<Worker>();
    api.disable.and.returnValue(call);
    actions.switchOff(makeWorker());
    expect(actions.busy(makeWorker())).toBeTrue();
    expect(actions.busy(makeWorker({ uuid: 'other' }))).toBeFalse();
    call.error(new HttpErrorResponse({ status: 500 }));
    expect(actions.busy(makeWorker())).toBeFalse();
  });
});
