// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { HttpErrorResponse } from '@angular/common/http';
import { Injectable, inject, signal } from '@angular/core';
import { MatDialog } from '@angular/material/dialog';
import { MatSnackBar } from '@angular/material/snack-bar';
import { Observable, Subject, catchError, filter, finalize, map, of, switchMap } from 'rxjs';
import { Worker, WorkerService } from '../../core/services/worker.service';
import { ConfirmDialogComponent, ConfirmDialogData } from '../../shared/confirm-dialog.component';
import { RenameWorkerDialogComponent } from './rename-worker-dialog.component';
import { actionErrorText } from './worker-cards.util';

/** What an action did to the list: a new row, a row that went, or something only the server's list tells. */
export type MachineChange = { row: Worker } | { gone: string } | { reload: true };

const RELOAD: MachineChange = { reload: true };

/** A machine that was set up together with the manager is made anew when the manager starts. */
function comesBack(worker: Worker): string {
  return worker.set_up_with_manager ? ' It was set up with the manager, so it comes back at the next manager start.' : '';
}

/**
 * What an admin does with a machine: asks first, calls the server, says why it refused. The page provides it and
 * listens to `changes`, so an answer also arrives when a refresh has taken the card away meanwhile.
 */
@Injectable()
export class MachineActionsService {
  private readonly service = inject(WorkerService);
  private readonly dialog = inject(MatDialog);
  private readonly snackBar = inject(MatSnackBar);

  readonly changes = new Subject<MachineChange>();
  /** The machines with a call under way. */
  private readonly running = signal<ReadonlySet<string>>(new Set());

  busy(worker: Worker): boolean { return this.running().has(worker.uuid); }

  /** Sends the code the page showed, so a machine that enrolled again meanwhile is not accepted. */
  accept(worker: Worker): void {
    const code = worker.verify_code;
    if (!code) return;
    this.ask(worker, {
      title: 'Accept machine', confirmText: 'Accept',
      message: `Verify code: ${code}. Accept the machine named "${worker.name}" only if this code matches the one `
        + 'shown on that machine. It will start taking renders.',
    }, () => this.service.accept(worker.uuid, code).pipe(map(row => ({ row }))));
  }

  refuse(worker: Worker): void {
    this.takeAway(worker, {
      title: 'Refuse machine', confirmText: 'Refuse',
      message: `Refuse ${worker.name}? It is removed from the list. To join later it has to enroll again.` + comesBack(worker),
    });
  }

  remove(worker: Worker): void {
    this.takeAway(worker, {
      title: 'Remove machine', confirmText: 'Remove',
      message: `Remove ${worker.name}? What it renders goes back to the queue.` + comesBack(worker),
    });
  }

  rename(worker: Worker): void {
    this.dialog.open(RenameWorkerDialogComponent, { data: worker, width: '420px' }).afterClosed().pipe(
      filter((row): row is Worker => !!row),
    ).subscribe(row => this.changes.next({ row }));
  }

  switchOff(worker: Worker): void {
    this.ask(worker, {
      title: 'Turn off for Sethlans', confirmText: 'Turn off',
      message: `Turn off ${worker.name} for Sethlans? The computer itself keeps running, but it takes no new renders until `
        + 'you turn it on for Sethlans again. A render running on it stops and goes back to the queue.',
    }, () => this.service.disable(worker.uuid).pipe(map(row => ({ row }))));
  }

  switchOn(worker: Worker): void {
    this.ask(worker, {
      title: 'Turn on for Sethlans', confirmText: 'Turn on',
      message: `Turn on ${worker.name} for Sethlans? It takes renders again.`,
    }, () => this.service.enable(worker.uuid).pipe(map(row => ({ row }))));
  }

  speedTest(worker: Worker): void {
    this.ask(worker, {
      title: 'Speed test', confirmText: 'Run again',
      message: `Run the speed test (benchmark) of ${worker.name} again? It takes no Blender renders until the new test passes.`,
    }, () => this.service.rerunBenchmarks(worker.uuid).pipe(map(() => RELOAD)));
  }

  revokeKey(worker: Worker): void {
    this.ask(worker, {
      title: 'Revoke its key', confirmText: 'Revoke key',
      message: `Revoke the key (token) of ${worker.name}? The machine stops working at once. When it enrolls again it `
        + 'waits for your approval.',
    }, () => this.service.revokeToken(worker.uuid).pipe(map(() => RELOAD)), RELOAD);
  }

  joinAgain(worker: Worker): void {
    this.ask(worker, {
      title: 'Make it join again', confirmText: 'Join again',
      message: `Make ${worker.name} join again? Its key is deleted, so it stops working at once. `
        + 'It enrolls again with its machine id and waits for your approval before it renders.',
    }, () => this.service.forceReenroll(worker.uuid).pipe(map(() => RELOAD)), RELOAD);
  }

  private takeAway(worker: Worker, question: ConfirmDialogData): void {
    const gone: MachineChange = { gone: worker.uuid };
    this.ask(worker, question, () => this.service.remove(worker.uuid).pipe(map(() => gone)), gone);
  }

  /** `whenGone`: what it means that the server does not know the machine any more; else that is a refusal. */
  private ask(
    worker: Worker, data: ConfirmDialogData, call: () => Observable<MachineChange>, whenGone?: MachineChange,
  ): void {
    this.dialog.open(ConfirmDialogComponent, { data }).afterClosed().pipe(
      filter((sure: unknown) => sure === true && !this.busy(worker)),
      switchMap(() => {
        this.mark(worker.uuid, true);
        return call().pipe(
          catchError((error: HttpErrorResponse) => {
            if (error.status === 404 && whenGone) return of(whenGone);
            this.snackBar.open(actionErrorText(error.status, error.error), 'Dismiss', { duration: 5000 });
            // The machine is not as the page shows it, for example because its code changed.
            return [400, 404, 409].includes(error.status) ? of(RELOAD) : of();
          }),
          finalize(() => this.mark(worker.uuid, false)),
        );
      }),
    ).subscribe(change => this.changes.next(change));
  }

  private mark(uuid: string, on: boolean): void {
    this.running.update(running => {
      const next = new Set(running);
      if (on) next.add(uuid); else next.delete(uuid);
      return next;
    });
  }
}
