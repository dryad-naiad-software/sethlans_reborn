// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import {
  ChangeDetectionStrategy, Component, DestroyRef, ElementRef, OnInit, computed, inject, signal, viewChild,
} from '@angular/core';
import { takeUntilDestroyed, toSignal } from '@angular/core/rxjs-interop';
import { MatButtonModule } from '@angular/material/button';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { ActivatedRoute, Params, Router } from '@angular/router';
import { Subscription, distinctUntilChanged, map } from 'rxjs';
import { LogService } from '../../core/services/log.service';
import { MachineLog, MachineLogState } from '../../core/services/log.types';
import { WorkerService } from '../../core/services/worker.service';
import { focusKeeper } from '../../shared/keep-focus.util';
import { logFileName, saveText } from '../../shared/log-file.util';
import { NamedChoice } from '../../shared/named-choice.util';
import { LogLinesComponent } from './log-lines.component';
import { Chosen, LogsFilterComponent } from './logs-filter.component';
import {
  LogCopy, LogsView, ageText, copyTime, countText, fileText, matching, readView, sameLines, sameView, stateText,
} from './logs-view.util';

/** A machine that has not answered for this long is said to be late. */
export const LATE_MS = 45_000;

/** The newest lines of the manager's log or of a machine's, which is asked for them while the page is open. */
@Component({
  selector: 'app-logs-page',
  standalone: true,
  imports: [MatButtonModule, MatProgressSpinnerModule, LogLinesComponent, LogsFilterComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './logs-page.component.html',
  styles: [`
    .tools { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 10px; margin-top: 18px; }
    app-logs-filter { flex: 1 1 520px; }
    .buttons { display: flex; gap: 10px; }
    .state { min-height: 22px; margin: 8px 0 0; }
    .about { display: flex; align-items: center; justify-content: space-between; gap: 10px; min-height: 48px; color: var(--dim); }
    .about p { margin: 0; }
    .show-new { flex: none; }
    @media (max-width: 599.98px) {
      .tools { display: grid; margin-top: 12px; }
      .buttons button { flex: 1; min-height: 44px; }
      .state { min-height: 44px; }
    }
  `],
})
export class LogsPageComponent implements OnInit {
  private readonly service = inject(LogService);
  private readonly workers = inject(WorkerService);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);
  private readonly destroyRef = inject(DestroyRef);
  private readonly heading = viewChild.required<ElementRef<HTMLElement>>('heading');
  private readonly keepFocus = focusKeeper(this.heading);
  private readonly box = viewChild(LogLinesComponent);
  private reading?: Subscription;
  /** The request that waits for an answer, and since when this page has seen it. */
  private asked = { at: '', seen: 0 };

  private readonly view$ = this.route.queryParamMap.pipe(map(readView), distinctUntilChanged(sameView));
  protected readonly view = toSignal(this.view$, { requireSync: true });
  protected readonly machines = signal<readonly NamedChoice[]>([]);
  /** The copy that is shown; null while there is none. */
  protected readonly copy = signal<LogCopy | null>(null);
  /** A newer copy that waits because somebody reads or has text selected. */
  protected readonly newer = signal<LogCopy | null>(null);
  protected readonly state = signal<MachineLogState | null>(null);
  protected readonly late = signal(false);
  protected readonly paused = signal(false);
  protected readonly failing = signal(false);
  /** The chosen machine was removed; asking again cannot help. */
  protected readonly gone = signal(false);
  /** How many lines were found, for screen readers, once after each choice. */
  protected readonly found = signal('');

  protected readonly lines = computed(() => matching(this.copy()?.lines ?? [], this.view()), { equal: sameLines });
  protected readonly nothing = computed(() => this.copy()?.lines.length ? 'No line matches.' : 'This log has no lines yet.');
  protected readonly stateText = computed(() => {
    const state = this.state();
    if (this.gone()) return 'This machine does not exist any more.';
    if (this.paused()) return 'Paused.';
    if (this.failing()) return `The log could not be read. Trying again.${this.copy() ? ' These lines are from before.' : ''}`;
    return state ? stateText(state, !!this.copy(), this.late()) : '';
  });
  /** Nothing to show yet, but it is on its way. */
  protected readonly loading = computed(() => {
    const state = this.state();
    return !this.copy() && !this.paused() && !this.gone() && (!state || state === 'none' || state === 'waiting');
  });
  protected readonly count = computed(() => {
    const copy = this.copy();
    return copy ? `${countText(copy, this.lines().length)}, as of ${copyTime(copy.at)}` : '';
  });
  /** Only for a copy that no newer one follows. */
  protected readonly age = signal('');

  constructor() { this.destroyRef.onDestroy(() => this.reading?.unsubscribe()); }

  ngOnInit(): void {
    this.workers.list().pipe(takeUntilDestroyed(this.destroyRef)).subscribe({
      next: list => this.machines.set(list.filter(({ approval }) => approval === 'accepted')
        .map(({ uuid, name }) => ({ value: uuid, label: name })).sort((a, b) => a.label.localeCompare(b.label))),
      error: () => undefined, // the manager's log can still be read
    });
    let machine: string | null = null;
    this.view$.pipe(takeUntilDestroyed(this.destroyRef)).subscribe(view => {
      if (view.machine !== machine) this.open(machine = view.machine);
      else this.sayFound(view);
    });
  }

  /** Another log: nothing of the last one stays. */
  private open(machine: string): void {
    this.keepFocus();
    this.copy.set(null);
    this.newer.set(null);
    this.state.set(null);
    this.found.set('');
    this.age.set('');
    this.gone.set(false);
    this.paused.set(false);
    this.start(machine);
  }

  private start(machine: string): void {
    this.reading?.unsubscribe();
    this.failing.set(false);
    this.late.set(false);
    this.asked = { at: '', seen: 0 };
    const failed = (): void => this.failing.set(true);
    // Only a 401 or 403 ends it, and the interceptor says why.
    const error = (): void => this.paused.set(true);
    this.reading = machine
      ? this.service.watchMachine(machine, failed).subscribe({ next: log => this.takeMachine(log), error })
      : this.service.watchManager(failed).subscribe({ next: ({ read_at: at, cut, lines }) => this.take({ at, cut, lines }), error });
  }

  private takeMachine(log: MachineLog | 'gone'): void {
    if (log === 'gone') return this.gone.set(true);
    const { state, requested_at, received_at: at, cut, lines } = log;
    if (state !== 'waiting') this.asked.at = '';
    else if (requested_at !== this.asked.at) this.asked = { at: requested_at ?? '', seen: Date.now() };
    const waited = Date.now() - this.asked.seen;
    // The first of the two also holds for a copy that was old when the page was opened.
    const old = !!at && !!requested_at && Date.parse(requested_at) - Date.parse(at) > LATE_MS;
    this.late.set(state === 'waiting' && (old || waited > LATE_MS));
    this.state.set(state);
    this.take(at ? { at, cut, lines } : null);
    const shown = this.copy();
    this.age.set(shown && (this.late() || state === 'offline' || state === 'too_old') ? ageText(shown.at) : '');
  }

  /** Shows a copy unless that would move what somebody reads; the button above the lines shows it then. */
  private take(fresh: LogCopy | null): void {
    this.failing.set(false);
    const box = this.box();
    const quiet = !fresh || !this.copy() || !box || box.canFollow()
      || sameLines(this.lines(), matching(fresh.lines, this.view()));
    if (!quiet) return this.newer.set(fresh);
    this.keepFocus();
    this.newer.set(null);
    const shown = this.copy();
    const same = shown && fresh && shown.at === fresh.at && shown.cut === fresh.cut && sameLines(shown.lines, fresh.lines);
    if (!same) this.copy.set(fresh);
  }

  protected showNewer(): void {
    this.useNewest();
    // The button goes with its click.
    this.box()?.focus();
  }

  protected togglePause(): void {
    const paused = !this.paused();
    this.paused.set(paused);
    if (paused) this.reading?.unsubscribe();
    else this.start(this.view().machine);
  }

  protected download(): void {
    const copy = this.copy();
    if (!copy) return;
    const { machine } = this.view();
    const about = `${countText(copy, this.lines().length)}, as of ${copy.at}`;
    const name = machine ? this.machines().find(({ value }) => value === machine)?.label ?? 'machine' : 'manager';
    saveText(logFileName(name), fileText(`Log of ${name}`, about, this.lines()));
  }

  protected search(search: string): void {
    // One entry in the browser's history for the page, not one per typed letter.
    this.go({ search: search || null }, true);
  }

  protected choose({ name, value }: Chosen): void { this.go({ [name]: value || null }); }

  private go(queryParams: Params, replaceUrl = false): void {
    void this.router.navigate([], { relativeTo: this.route, queryParams, queryParamsHandling: 'merge', replaceUrl });
  }

  /** The reader chose other lines of the same log: they start at the newest. */
  private sayFound(view: LogsView): void {
    this.useNewest();
    const copy = this.copy();
    if (copy) this.found.set(countText(copy, matching(copy.lines, view).length));
  }

  private useNewest(): void {
    const newer = this.newer();
    if (newer) this.copy.set(newer);
    this.newer.set(null);
    this.box()?.goToEnd();
  }
}
