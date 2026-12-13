// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { HttpErrorResponse } from '@angular/common/http';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { MatDialog } from '@angular/material/dialog';
import { MatSnackBar } from '@angular/material/snack-bar';
import { Subject, of, throwError } from 'rxjs';
import { AuthService } from '../../core/services/auth.service';
import { Worker, WorkerService } from '../../core/services/worker.service';
import { WorkerActionsComponent } from './worker-actions.component';
import { makeWorker, WORKER_UUID } from './worker-cards.fixtures';

describe('WorkerActionsComponent', () => {
  let service: jasmine.SpyObj<WorkerService>;
  let snack: jasmine.SpyObj<MatSnackBar>;
  let changed: Worker[];
  let removed: string[];
  let reloads: number;

  async function setup(worker: Worker, isStaff = true): Promise<ComponentFixture<WorkerActionsComponent>> {
    service = jasmine.createSpyObj('WorkerService', ['accept', 'disable', 'enable', 'remove', 'revokeToken', 'forceReenroll']);
    snack = jasmine.createSpyObj('MatSnackBar', ['open']);
    await TestBed.configureTestingModule({
      imports: [WorkerActionsComponent, NoopAnimationsModule],
      providers: [
        { provide: WorkerService, useValue: service },
        { provide: MatSnackBar, useValue: snack },
        { provide: AuthService, useValue: { user: { username: 'admin', is_staff: isStaff } } },
      ],
    }).compileComponents();
    const fixture = TestBed.createComponent(WorkerActionsComponent);
    fixture.componentInstance.worker = worker;
    changed = [];
    removed = [];
    reloads = 0;
    fixture.componentInstance.reload.subscribe(() => reloads++);
    fixture.componentInstance.changed.subscribe((w: Worker) => changed.push(w));
    fixture.componentInstance.removed.subscribe((u: string) => removed.push(u));
    fixture.detectChanges();
    return fixture;
  }

  function confirmWith(answer: boolean): jasmine.Spy {
    return spyOn(TestBed.inject(MatDialog), 'open').and.returnValue({ afterClosed: () => of(answer) } as never);
  }

  function click(f: ComponentFixture<WorkerActionsComponent>, cls: string): void {
    f.nativeElement.querySelector(`button.${cls}`).click();
    f.detectChanges();
  }

  it('shows no buttons for a non-admin', async () => {
    const f = await setup(makeWorker(), false);
    expect(f.nativeElement.querySelectorAll('button').length).toBe(0);
  });

  it('names the worker in each button label', async () => {
    const f = await setup(makeWorker({ name: 'studio' }));
    expect(f.nativeElement.querySelector('.remove-btn').getAttribute('aria-label')).toBe('Remove studio');
    expect(f.nativeElement.querySelector('.disable-btn').getAttribute('aria-label')).toBe('Disable studio');
  });

  it('Disable calls its uuid route, applies the answer and warns about running jobs', async () => {
    const f = await setup(makeWorker());
    const answer = makeWorker({ disabled: true, status: 'DISABLED' });
    service.disable.and.returnValue(of(answer));
    const open = confirmWith(true);
    click(f, 'disable-btn');
    expect(service.disable).toHaveBeenCalledWith(WORKER_UUID);
    expect((open.calls.mostRecent().args[1]!.data as { message: string }).message)
      .toContain('Its running jobs go back to the queue.');
    expect(changed).toEqual([answer]);
  });

  it('Enable calls its uuid route and applies the answer', async () => {
    const f = await setup(makeWorker({ disabled: true }));
    const answer = makeWorker();
    service.enable.and.returnValue(of(answer));
    confirmWith(true);
    click(f, 'enable-btn');
    expect(service.enable).toHaveBeenCalledWith(WORKER_UUID);
    expect(changed).toEqual([answer]);
  });

  it('does nothing when the dialog is cancelled', async () => {
    const f = await setup(makeWorker());
    confirmWith(false);
    click(f, 'disable-btn');
    expect(service.disable).not.toHaveBeenCalled();
  });

  it('disables the buttons while a call runs', async () => {
    const f = await setup(makeWorker());
    const call$ = new Subject<Worker>();
    service.disable.and.returnValue(call$);
    confirmWith(true);
    click(f, 'disable-btn');
    expect(f.componentInstance.busy).toBeTrue();
    expect(f.nativeElement.querySelector('.remove-btn').disabled).toBeTrue();
    call$.next(makeWorker());
    call$.complete();
    f.detectChanges();
    expect(f.componentInstance.busy).toBeFalse();
    expect(f.nativeElement.querySelector('.remove-btn').disabled).toBeFalse();
  });

  it('shows the server text on an error, clears busy and keeps the row', async () => {
    const f = await setup(makeWorker());
    service.remove.and.returnValue(throwError(() =>
      new HttpErrorResponse({ status: 409, error: { detail: 'Still busy.' } })));
    confirmWith(true);
    click(f, 'remove-btn');
    expect(snack.open.calls.mostRecent().args[0]).toBe('Still busy.');
    expect(f.componentInstance.busy).toBeFalse();
    expect(removed).toEqual([]);
  });

  it('treats a 404 on Remove as done', async () => {
    const f = await setup(makeWorker());
    service.remove.and.returnValue(throwError(() => new HttpErrorResponse({ status: 404 })));
    confirmWith(true);
    click(f, 'remove-btn');
    expect(removed).toEqual([WORKER_UUID]);
    expect(snack.open).not.toHaveBeenCalled();
  });

  it('WM-ADM-1, WM-ID-5: Accept sends the code shown on the row and names it in the confirm text', async () => {
    const f = await setup(makeWorker({ approval: 'pending', verify_code: 'QWER2345' }));
    const answer = makeWorker();
    service.accept.and.returnValue(of(answer));
    const open = confirmWith(true);
    click(f, 'accept-btn');
    expect(service.accept).toHaveBeenCalledWith(WORKER_UUID, 'QWER2345');
    const message = (open.calls.mostRecent().args[1]!.data as { message: string }).message;
    expect(message.startsWith('Verify code: QWER2345. Accept the worker named')).toBeTrue();
    expect(message).toContain('named "render-01" only if');
    expect(changed).toEqual([answer]);
  });

  it('WM-ID-5: a 409 on Accept shows the server text and reloads the row', async () => {
    const f = await setup(makeWorker({ approval: 'pending' }));
    service.accept.and.returnValue(throwError(() =>
      new HttpErrorResponse({ status: 409, error: { detail: 'The verify code changed.' } })));
    confirmWith(true);
    click(f, 'accept-btn');
    expect(snack.open.calls.mostRecent().args[0]).toBe('The verify code changed.');
    expect(reloads).toBe(1);
  });

  it('WM-ADM-1: a 400 on Accept shows the server detail', async () => {
    const f = await setup(makeWorker({ approval: 'pending' }));
    service.accept.and.returnValue(throwError(() =>
      new HttpErrorResponse({ status: 400, error: { detail: 'Enter the 8-character verify code.' } })));
    confirmWith(true);
    click(f, 'accept-btn');
    expect(snack.open.calls.mostRecent().args[0]).toBe('Enter the 8-character verify code.');
  });

  it('WM-ID-5: Accept without a verify code does not call the server', async () => {
    const f = await setup(makeWorker({ approval: 'pending', verify_code: null }));
    const open = confirmWith(true);
    click(f, 'accept-btn');
    expect(open).not.toHaveBeenCalled();
    expect(service.accept).not.toHaveBeenCalled();
    expect(snack.open).toHaveBeenCalled();
  });

  const tokenCases = [
    { cls: 'revoke-btn', call: 'revokeToken' as const, text: 'Revoke the token of studio? The worker stops working at once. When it enrolls again it waits for your approval.' },
    { cls: 'reenroll-btn', call: 'forceReenroll' as const, text: 'Force studio to enroll again?' },
  ];
  for (const c of tokenCases) {
    it(`WM-ID-3: ${c.call} confirms with its text, calls its route and reloads the list`, async () => {
      const f = await setup(makeWorker({ name: 'studio' }));
      service[c.call].and.returnValue(of({ detail: 'ok' }));
      const open = confirmWith(true);
      click(f, c.cls);
      expect((open.calls.mostRecent().args[1]!.data as { message: string }).message).toContain(c.text);
      expect(service[c.call]).toHaveBeenCalledWith(WORKER_UUID);
      expect(reloads).toBe(1);
    });
  }

  it('WM-ID-3: a worker without a token has no token actions', async () => {
    const f = await setup(makeWorker({ has_token: false }));
    expect(f.nativeElement.querySelector('.revoke-btn')).toBeNull();
    expect(f.nativeElement.querySelector('.reenroll-btn')).toBeNull();
  });

  it('WM-NM-7: Rename opens the dialog and shows the answer', async () => {
    const f = await setup(makeWorker());
    const answer = makeWorker({ name: 'Studio A' });
    const open = confirmWith(true);
    open.and.returnValue({ afterClosed: () => of(answer) } as never);
    click(f, 'rename-btn');
    expect(changed).toEqual([answer]);
  });
});
