// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import {
  Component, DestroyRef, ElementRef, OnInit, computed, inject, signal, viewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ActivatedRoute } from '@angular/router';
import { MatButtonModule } from '@angular/material/button';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { Subscription } from 'rxjs';
import { Worker, WorkerService } from '../../core/services/worker.service';
import { focusKeeper } from '../../shared/keep-focus.util';
import { EnrollmentKeyPanelComponent } from './enrollment-key-panel.component';
import { JoinBoxComponent } from './join-box.component';
import { MachineActionsService, MachineChange } from './machine-actions.service';
import { MachineCardComponent } from './machine-card.component';
import { machinesSentence, orderMachines } from './machine-list.util';
import { WorkerCardPatch, withAnswer } from './worker-row.util';

/** The Machines page: what waits to join on top, then a card per machine. */
@Component({
  selector: 'app-worker-list',
  standalone: true,
  imports: [MatButtonModule, MatProgressSpinnerModule, EnrollmentKeyPanelComponent, JoinBoxComponent, MachineCardComponent],
  providers: [MachineActionsService],
  template: `
    <div class="header">
      <div class="title">
        <h1 #heading tabindex="-1">Machines</h1>
        <p class="sentence">{{ sentence() }}</p>
      </div>
      <button #addButton mat-raised-button color="primary" type="button" class="add-machine" aria-controls="add-worker"
              [attr.aria-expanded]="adding()" (click)="setAdding(!adding())">Add a machine</button>
    </div>
    @if (adding()) {
      <app-enrollment-key-panel (closed)="closePanel()" (pendingRemoved)="reload()" />
    }
    <p class="update-failed" role="status">
      @if (updateFailed()) { Last update failed. Retrying. }
    </p>

    @if (loading()) {
      <mat-spinner diameter="40" />
    }
    <ul #list class="machines" role="list">
      @for (worker of waiting(); track worker.uuid) {
        <li><app-join-box [worker]="worker" [open]="opened().has(worker.uuid)"
                          (toggled)="toggle(worker.uuid)" (cardsUpdated)="patch(worker.uuid, $event)" /></li>
      }
      @for (worker of accepted(); track worker.uuid) {
        <li><app-machine-card [worker]="worker" [open]="opened().has(worker.uuid)"
                              (toggled)="toggle(worker.uuid)" (cardsUpdated)="patch(worker.uuid, $event)" /></li>
      }
    </ul>
  `,
  styles: [`
    .header { display: flex; flex-wrap: wrap; align-items: flex-start; justify-content: space-between; gap: 10px 16px; }
    h1 { margin: 0; outline: none; }
    .sentence { min-height: 23px; margin: 0; color: var(--dim); font-size: 16px; }
    .update-failed { min-height: 22px; margin: 0; color: var(--bad); }
    .machines { container: machines / inline-size; display: grid; grid-template-columns: minmax(0, 1fr); gap: 14px; margin: 0; padding: 0; list-style: none; }
  `],
})
export class WorkerListComponent implements OnInit {
  private readonly service = inject(WorkerService);
  private readonly actions = inject(MachineActionsService);
  private readonly route = inject(ActivatedRoute);
  private readonly destroyRef = inject(DestroyRef);
  private readonly heading = viewChild.required<ElementRef<HTMLElement>>('heading');
  private readonly list = viewChild.required<ElementRef<HTMLElement>>('list');
  private readonly addButton = viewChild.required('addButton', { read: ElementRef<HTMLElement> });
  private readonly keepFocus = focusKeeper(this.heading);
  private reloading?: Subscription;

  /** Null until the first answer. */
  protected readonly workers = signal<readonly Worker[] | null>(null);
  protected readonly loading = signal(true);
  /** A refresh failed and the next one has not come yet; the machines stay as they were (#261). */
  protected readonly updateFailed = signal(false);
  /** The machines whose details are open; they stay open across refreshes. */
  protected readonly opened = signal<ReadonlySet<string>>(new Set());
  /** Whether "Add a machine" is open. */
  protected readonly adding = signal(this.route.snapshot.fragment === 'add-worker');
  private panelClosedByHand = false;

  protected readonly sentence = computed(() => {
    const workers = this.workers();
    return workers ? machinesSentence(workers) : '';
  });
  protected readonly waiting = computed(() => (this.workers() ?? []).filter(worker => worker.approval === 'pending'));
  protected readonly accepted = computed(() => (this.workers() ?? []).filter(worker => worker.approval !== 'pending'));

  constructor() {
    this.actions.changes.pipe(takeUntilDestroyed()).subscribe(change => this.apply(change));
    this.destroyRef.onDestroy(() => this.reloading?.unsubscribe());
  }

  ngOnInit(): void {
    const failed = (): void => { this.loading.set(false); this.updateFailed.set(true); };
    this.service.pollList(failed).pipe(takeUntilDestroyed(this.destroyRef)).subscribe({
      next: fresh => {
        this.loading.set(false);
        this.updateFailed.set(false);
        this.refresh(fresh);
      },
      // Only a 401 or 403 ends it; nothing tries again then, so the page does not say so.
      error: () => { this.loading.set(false); this.updateFailed.set(false); },
    });
  }

  /** Reads the list once now: a code changed, a key was revoked, waiting machines were removed. */
  protected reload(): void {
    this.reloading?.unsubscribe();
    this.reloading = this.service.list().subscribe({
      next: fresh => this.refresh(fresh),
      error: () => undefined, // the next refresh shows the failure
    });
  }

  protected toggle(uuid: string): void {
    this.opened.update(opened => {
      const next = new Set(opened);
      if (!next.delete(uuid)) next.add(uuid);
      return next;
    });
  }

  protected setAdding(open: boolean): void {
    this.adding.set(open);
    this.panelClosedByHand = !open;
  }

  protected closePanel(): void {
    this.setAdding(false);
    this.addButton().nativeElement.focus();
  }

  /** The answer of an action on the cards of a machine, shown without waiting for the next refresh. */
  protected patch(uuid: string, patch: WorkerCardPatch): void {
    this.show((this.workers() ?? []).map(worker => worker.uuid === uuid ? { ...worker, ...patch } : worker));
  }

  private apply(change: MachineChange): void {
    if ('reload' in change) return this.reload();
    const workers = this.workers() ?? [];
    this.show('gone' in change
      ? workers.filter(worker => worker.uuid !== change.gone)
      : workers.map(worker => worker.uuid === change.row.uuid ? withAnswer(worker, change.row) : worker));
  }

  private refresh(fresh: readonly Worker[]): void {
    this.show(orderMachines(this.workers() ?? [], fresh, this.inUse()));
  }

  /** Somebody has a menu open or the focus on a machine. */
  private inUse(): boolean {
    const list = this.list().nativeElement;
    return list.contains(document.activeElement) || !!list.querySelector('.more-button[aria-expanded=true]');
  }

  private show(workers: readonly Worker[]): void {
    this.keepFocus();
    this.workers.set(workers);
    const known = new Set(workers.map(worker => worker.uuid));
    this.opened.update(opened => new Set([...opened].filter(uuid => known.has(uuid))));
    // Without any machine this is the only thing to do here.
    if (!workers.length && !this.panelClosedByHand) this.adding.set(true);
  }
}
