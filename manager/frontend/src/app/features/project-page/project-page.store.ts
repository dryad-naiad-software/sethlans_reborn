// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { HttpErrorResponse } from '@angular/common/http';
import { Injectable, computed, inject, signal } from '@angular/core';
import { takeUntilDestroyed, toObservable } from '@angular/core/rxjs-interop';
import { Observable, Subject, catchError, forkJoin, of, startWith, switchMap, takeWhile } from 'rxjs';
import { poll } from '../../core/services/polling.util';
import { MAX_RENDERS, ProjectRender, ProjectRenders, ProjectRendersService } from '../../core/services/project-renders.service';
import { ProjectDetail, ProjectService } from '../../core/services/project.service';
import { keepOrder } from '../../shared/keep-order.util';

/** So many other renders are shown at first, and with each "Show more". */
export const RENDERS_STEP = 25;

/** Names a render in the address, for example `animation-12`. */
export function renderKey({ kind, id }: Pick<ProjectRender, 'kind' | 'id'>): string { return `${kind}-${id}`; }

interface Row { id: string; render: ProjectRender; }
interface Answer { project: ProjectDetail; renders: ProjectRenders; limit: number; }

/**
 * The project and its renders, read again at every refresh. Which render is on top does not change by itself:
 * it is the one the address names, else the one that was current when the page opened.
 */
@Injectable()
export class ProjectPageStore {
  private readonly projects = inject(ProjectService);
  private readonly service = inject(ProjectRendersService);

  /** Set by the page, from the address. */
  readonly projectId = signal<string | null>(null);
  readonly wanted = signal<string | null>(null);

  readonly project = signal<ProjectDetail | null>(null);
  readonly failed = signal(false);
  /** No such project, or not this person's. */
  readonly missing = signal(false);
  /** Something on the page may go away with the answer that comes now. */
  readonly changing = new Subject<void>();
  private readonly count = signal(0);
  private readonly rows = signal<Row[] | null>(null);
  private readonly shown = signal(RENDERS_STEP);
  /** So many are asked for besides, to find the render the address names among older ones. */
  private readonly reach = signal(0);
  /** The last answer held all there are to have. */
  private readonly complete = signal(false);
  /** This render of the address was looked for among all there are, and is not there. */
  private readonly sought = signal<string | null>(null);
  /** The renders of the last answer, in the server's order. */
  private keys: string[] = [];
  private readonly first = signal<string | null>(null);
  private readonly again = new Subject<void>();

  private readonly limit = computed(() => Math.min(MAX_RENDERS, Math.max(this.reach(), this.shown() + 1)));
  private readonly place = computed(() => {
    const rows = this.rows() ?? [];
    const at = (key: string | null): number => rows.findIndex(row => row.id === key);
    return Math.max(0, at(this.wanted()) >= 0 ? at(this.wanted()) : at(this.first()));
  });

  /** Null until the first answer. */
  readonly loaded = computed(() => this.rows() !== null
    && (this.found() || this.complete() || this.sought() === this.wanted()));
  private readonly found = computed(() => {
    const key = this.wanted();
    return key === null || !!this.rows()?.some(row => row.id === key);
  });
  readonly top = computed<ProjectRender | null>(() => this.rows()?.[this.place()]?.render ?? null);
  private readonly rest = computed(() => (this.rows() ?? []).filter((_, index) => index !== this.place()));
  readonly others = computed(() => this.rest().slice(0, this.shown()).map(row => row.render));
  readonly hasMore = computed(() => this.count() - 1 > this.shown() && this.shown() < MAX_RENDERS - 1);
  /** The address names a render that was deleted, or never was. */
  readonly gone = computed(() => this.loaded() && !this.found());
  /** Something of it still waits or renders, as far as the page knows. */
  readonly open = computed(() => (this.rows() ?? []).some(
    ({ render }) => ['rendering', 'waiting', 'paused'].includes(render.state)) || this.count() > (this.rows() ?? []).length);

  constructor() {
    toObservable(this.projectId).pipe(
      switchMap(id => {
        this.reset();
        return id === null ? of(null) : this.answers(id);
      }),
      takeUntilDestroyed(),
    ).subscribe({
      next: answer => { if (answer) this.show(answer); },
      error: () => this.failed.set(true), // 401 or 403: the interceptor says why
    });
    // The address can name another render without a new answer.
    toObservable(this.wanted).pipe(takeUntilDestroyed()).subscribe(() => this.lookFurther());
  }

  refresh(): void { this.again.next(); }

  showMore(): void { this.shown.update(shown => shown + RENDERS_STEP); }

  /** The next answer decides which render is on top, for example a new one. */
  startOver(): void {
    this.first.set(null);
    this.refresh();
  }

  private reset(): void {
    this.project.set(null);
    this.rows.set(null);
    this.first.set(null);
    this.failed.set(false);
    this.missing.set(false);
    this.shown.set(RENDERS_STEP);
    this.reach.set(0);
    this.sought.set(null);
  }

  private answers(id: string): Observable<Answer | null> {
    const ask = (limit: number): Observable<Answer | null> => poll(() => forkJoin({
      project: this.projects.get(id), renders: this.service.list(id, limit), limit: of(limit),
    }).pipe(catchError((error: unknown) => {
      if ((error as HttpErrorResponse | null)?.status !== 404) throw error;
      this.missing.set(true);
      return of(null);
    })), () => this.failed.set(true)).pipe(takeWhile(answer => answer !== null));
    return this.limit$.pipe(switchMap(limit => this.again.pipe(startWith(undefined), switchMap(() => ask(limit)))));
  }

  private readonly limit$ = toObservable(this.limit);

  private show({ project, renders, limit }: Answer): void {
    this.changing.next();
    this.failed.set(false);
    this.project.set(project);
    this.count.set(renders.count);
    this.complete.set(renders.count <= renders.results.length || limit >= MAX_RENDERS);
    const fresh = renders.results.map(render => ({ id: renderKey(render), render }));
    this.keys = fresh.map(row => row.id);
    const known = this.first() !== null && this.rows();
    this.rows.set(known ? keepOrder(known, fresh) : fresh);
    if (!fresh.some(row => row.id === this.first())) this.first.set(fresh[0]?.id ?? null);
    this.lookFurther();
  }

  /**
   * Asks for all renders once to find the one of the address, then only as far as its place. Another `reach` asks
   * the server at once, so this must come to rest: a render that is not there is looked for once, and the place
   * is the server's, not that on the page, which keeps its own order.
   */
  private lookFurther(): void {
    const key = this.wanted();
    if (!key || !this.rows()) return;
    const at = this.keys.indexOf(key);
    if (at < 0) {
      if (this.complete()) {
        this.sought.set(key);
        this.reach.set(0);
      } else if (this.sought() !== key) this.reach.set(MAX_RENDERS);
    } else if (this.reach() >= MAX_RENDERS && at < MAX_RENDERS - 2 * RENDERS_STEP) this.reach.set(at + RENDERS_STEP);
  }
}
