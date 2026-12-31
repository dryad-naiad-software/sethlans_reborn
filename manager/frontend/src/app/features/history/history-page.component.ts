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
import { Observable, Subscription, distinctUntilChanged, map, of, switchMap } from 'rxjs';
import { ProjectService } from '../../core/services/project.service';
import { fieldErrors } from '../../core/services/refusal-text.util';
import { HistoryPage, HistoryQuery, RenderHistoryService } from '../../core/services/render-history.service';
import { WorkerService } from '../../core/services/worker.service';
import { focusKeeper } from '../../shared/keep-focus.util';
import { Chosen, HistoryFilterComponent, NamedChoice } from './history-filter.component';
import { DEFAULT_PERIOD, FROM_THE_START, readView, sameView, toQuery } from './history-query.util';
import { HistoryTableComponent } from './history-table.component';

/**
 * What the farm rendered, one line for each try, newest first. The list stands still while somebody reads it:
 * a line above it says when there is something newer. What is searched and chosen stays in the address.
 */
@Component({
  selector: 'app-history-page',
  standalone: true,
  imports: [MatButtonModule, MatProgressSpinnerModule, HistoryFilterComponent, HistoryTableComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './history-page.component.html',
  styles: [`
    app-history-filter { margin-top: 18px; }
    .above { display: flex; flex-wrap: wrap; align-items: center; min-height: 48px; }
    .problem { margin: 0; color: var(--bad); }
    .old { opacity: .6; }
    .empty-state { padding: 48px 0; color: var(--dim); text-align: center; }
    .empty-state p { margin: 0 0 16px; }
    .below { display: flex; justify-content: center; margin-top: 24px; }
  `],
})
export class HistoryPageComponent implements OnInit {
  private readonly service = inject(RenderHistoryService);
  private readonly projectService = inject(ProjectService);
  private readonly workerService = inject(WorkerService);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);
  private readonly destroyRef = inject(DestroyRef);
  private readonly heading = viewChild.required<ElementRef<HTMLElement>>('heading');
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;
  /** The place of the first line that "Show more" added; -1 for any other answer. */
  private firstNew = -1;
  private readonly keepFocus = focusKeeper(this.heading,
    () => this.host.querySelectorAll<HTMLElement>('.try .what')[this.firstNew]);
  private reading?: Subscription;
  /** The list that was shown when the page last looked for something newer. */
  private lookedFrom: HistoryPage | null = null;

  private readonly view$ = this.route.queryParamMap.pipe(map(readView), distinctUntilChanged(sameView));
  protected readonly view = toSignal(this.view$, { requireSync: true });
  /** All pages read so far as one; null until the first answer. */
  protected readonly history = signal<HistoryPage | null>(null);
  protected readonly busy = signal(false);
  protected readonly problem = signal('');
  /** The shown list belongs to an earlier choice. */
  protected readonly outdated = signal(false);
  protected readonly somethingNew = signal(false);
  /** Nothing at all was recorded yet, whatever is chosen; null while that is not known. */
  protected readonly neverAny = signal<boolean | null>(null);
  protected readonly keptText = computed(() => {
    const days = this.history()?.kept_days;
    return days ? `Kept for ${days} days.` : '';
  });
  protected readonly projects = signal<readonly NamedChoice[]>([]);
  protected readonly machines = signal<readonly NamedChoice[]>([]);
  /** What the last failed answer was asked for with. */
  protected again: () => void = () => undefined;

  constructor() { this.destroyRef.onDestroy(() => this.reading?.unsubscribe()); }

  ngOnInit(): void {
    const names = (rows: Observable<NamedChoice[]>, target: { set(value: NamedChoice[]): void }): void => {
      rows.pipe(map(list => list.sort((a, b) => a.label.localeCompare(b.label))), takeUntilDestroyed(this.destroyRef))
        .subscribe({ next: list => target.set(list), error: () => undefined }); // the other choices still work
    };
    names(this.projectService.list().pipe(map(list => list.map(({ id, name }) => ({ value: id, label: name })))), this.projects);
    names(this.workerService.list().pipe(map(list => list.filter(({ approval }) => approval === 'accepted')
      .map(({ uuid, name }) => ({ value: uuid, label: name })))), this.machines);
    this.view$.pipe(takeUntilDestroyed(this.destroyRef)).subscribe(() => {
      this.outdated.set(this.history() !== null);
      this.load();
    });
    this.service.look(() => this.newerQuery()).pipe(takeUntilDestroyed(this.destroyRef)).subscribe({
      next: ({ results: [newest] }) => {
        const shown = this.history();
        if (shown !== this.lookedFrom || !shown || !newest) return; // the list was read again meanwhile
        if (!shown.results.some(({ id }) => id === newest.id)) this.somethingNew.set(true);
      },
      error: () => undefined, // 401 or 403: the interceptor says why
    });
  }

  /** The newest tries of the choice, in place of what is shown. */
  protected load(): void {
    this.read(this.service.list(toQuery(this.view())).pipe(switchMap(page => this.withEmptiness(page))), page => {
      this.firstNew = -1;
      this.somethingNew.set(false);
      return page;
    }, () => this.load());
  }

  protected showMore(): void {
    const shown = this.history();
    if (!shown?.next || this.busy()) return;
    const query = { ...toQuery(this.view()), since: shown.since, cursor: shown.next };
    this.read(this.service.list(query), page => {
      this.firstNew = shown.results.length;
      return { ...page, results: [...shown.results, ...page.results] };
    }, () => this.showMore());
  }

  private read(answer: Observable<HistoryPage>, merge: (page: HistoryPage) => HistoryPage, again: () => void): void {
    this.reading?.unsubscribe();
    this.busy.set(true);
    this.reading = answer.subscribe({
      next: page => {
        const merged = merge(page);
        this.keepFocus();
        this.history.set(merged);
        this.outdated.set(false);
        this.problem.set('');
        this.busy.set(false);
      },
      error: (error: unknown) => {
        const { project, machine } = fieldErrors(error);
        this.problem.set(project ? 'This project does not exist any more.'
          : machine ? 'This machine does not exist any more.' : 'The history could not be read.');
        this.again = again;
        this.busy.set(false);
      },
    });
  }

  /** An empty answer alone does not say whether there is anything to find. */
  private withEmptiness(page: HistoryPage): Observable<HistoryPage> {
    if (page.results.length) return of(page);
    return this.service.list({ since: FROM_THE_START, limit: 1 }).pipe(map(any => {
      this.neverAny.set(!any.results.length);
      return page;
    }));
  }

  /** The newest try that ended with or after the first one shown; null while that is of no use. */
  private newerQuery(): HistoryQuery | null {
    const shown = this.history();
    if (!shown || this.busy() || this.outdated() || this.somethingNew()) return null;
    this.lookedFrom = shown;
    return { ...toQuery(this.view()), since: shown.results[0]?.ended_at ?? shown.since, limit: 1 };
  }

  protected search(search: string): void {
    // One entry in the browser's history for the page, not one per typed letter.
    this.go({ search: search || null }, true);
  }

  protected choose({ name, value }: Chosen): void {
    this.go({ [name]: name === 'period' && value === DEFAULT_PERIOD ? null : value || null });
  }

  protected showAll(): void {
    this.go({ search: null, project: null, machine: null, result: null, period: 'all' });
  }

  private go(queryParams: Params, replaceUrl = false): void {
    void this.router.navigate([], { relativeTo: this.route, queryParams, queryParamsHandling: 'merge', replaceUrl });
  }
}
