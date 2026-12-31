// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import {
  ChangeDetectionStrategy, Component, DestroyRef, ElementRef, OnInit, inject, signal, viewChild,
} from '@angular/core';
import { takeUntilDestroyed, toSignal } from '@angular/core/rxjs-interop';
import { ActivatedRoute, Params, Router } from '@angular/router';
import { MatButtonModule } from '@angular/material/button';
import { MatDialog } from '@angular/material/dialog';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { Subject, distinctUntilChanged, filter, map, startWith, switchMap } from 'rxjs';
import { Project, ProjectDetail, ProjectService } from '../../core/services/project.service';
import { ViewportService } from '../../core/services/viewport.service';
import { focusKeeper } from '../../shared/keep-focus.util';
import { keepOrder } from '../../shared/keep-order.util';
import { ProjectCardComponent } from '../../shared/project-card/project-card.component';
import { CreateProjectDialogComponent } from './create-project-dialog.component';
import { ProjectFilterComponent } from './project-filter.component';
import { ListView, PAGE_SIZE, readView, sameChoice, sameView, toQuery } from './project-list-query.util';

/** The projects as cards, newest activity first. What is searched and shown stays in the address. */
@Component({
  selector: 'app-project-list',
  standalone: true,
  imports: [MatButtonModule, MatProgressSpinnerModule, ProjectCardComponent, ProjectFilterComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './project-list.component.html',
  styles: [`
    .header { display: flex; flex-wrap: wrap; align-items: center; gap: 10px 14px; margin-bottom: 22px; }
    h1 { flex: 1 1 auto; margin: 0; outline: none; }
    app-project-filter { flex: 0 1 350px; }
    .empty-state { padding: 48px 0; color: var(--dim); text-align: center; }
    .empty-state p { margin: 0 0 16px; }
    .failed { margin: 0 0 16px; color: var(--bad); }
    .more { display: flex; justify-content: center; margin-top: 24px; }
    @media (max-width: 599.98px) { h1, app-project-filter { flex: 1 1 100%; } }
  `],
})
export class ProjectListComponent implements OnInit {
  private readonly service = inject(ProjectService);
  private readonly dialog = inject(MatDialog);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);
  private readonly destroyRef = inject(DestroyRef);
  private readonly heading = viewChild.required<ElementRef<HTMLElement>>('heading');
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;
  /** The place of the first card that "Show more projects" added; -1 for any other answer. */
  private firstNew = -1;
  private readonly keepFocus = focusKeeper(this.heading,
    () => this.host.querySelectorAll<HTMLElement>('.card-grid .name')[this.firstNew]);
  private readonly refresh = new Subject<void>();
  protected readonly viewport = inject(ViewportService);

  private readonly view$ = this.route.queryParamMap.pipe(map(readView), distinctUntilChanged(sameView));
  protected readonly view = toSignal(this.view$, { requireSync: true });
  /** Null until the first answer. */
  protected readonly projects = signal<ProjectDetail[] | null>(null);
  protected readonly hasMore = signal(false);
  protected readonly failed = signal(false);
  /** The view the shown projects belong to. */
  private answered?: ListView;
  /** The last answer said there is no project at all: nothing to search, and one button is enough. */
  protected readonly none = signal(false);

  ngOnInit(): void {
    this.view$.pipe(
      switchMap(view => this.refresh.pipe(
        startWith(undefined),
        switchMap(() => this.service.pollList(toQuery(view), () => this.fail())),
        map(rows => ({ view, rows })),
      )),
      takeUntilDestroyed(this.destroyRef),
    ).subscribe({
      next: ({ view, rows }) => this.show(view, rows),
      error: () => this.fail(), // 401 or 403: the interceptor says why
    });
    // `?new=1` comes from the menu; it goes at once, so a reload or Back does not ask again.
    this.route.queryParamMap.pipe(
      filter(params => params.get('new') === '1'), takeUntilDestroyed(this.destroyRef),
    ).subscribe(() => {
      // What opened it has gone: the phone's menu with its entry, or the button on Home.
      this.openCreateDialog(this.viewport.phone() ? '.menu-btn' : 'h1');
      this.go({ new: null }, true);
    });
  }

  private show(view: ListView, rows: ProjectDetail[]): void {
    this.keepFocus();
    this.failed.set(false);
    this.none.set(rows.length === 0 && view.search === '' && view.state === '');
    this.hasMore.set(rows.length > view.shown);
    const fresh = rows.slice(0, view.shown);
    const sameList = this.answered && sameChoice(this.answered, view);
    this.firstNew = sameList && this.answered && view.shown > this.answered.shown ? this.answered.shown : -1;
    this.projects.update(shown => sameList && shown ? keepOrder(shown, fresh) : fresh);
    this.answered = view;
  }

  /** Cards of the same choice stay; those of an earlier one would read as the answer to the new one. */
  private fail(): void {
    this.failed.set(true);
    if (this.answered && !sameChoice(this.answered, this.view())) {
      this.keepFocus();
      this.projects.set(null);
      this.none.set(false);
    }
  }

  protected search(search: string): void {
    // One entry in the history for the page, not one per typed letter.
    this.go({ search: search || null, show: null }, true);
  }

  protected chooseState(state: string): void {
    this.go({ state: state || null, show: null });
  }

  protected showAll(): void {
    this.go({ search: null, state: null, show: null });
  }

  protected showMore(): void {
    this.go({ show: this.view().shown + PAGE_SIZE }, true);
  }

  private go(queryParams: Params, replaceUrl = false): void {
    this.router.navigate([], { relativeTo: this.route, queryParams, queryParamsHandling: 'merge', replaceUrl });
  }

  protected reload(): void { this.refresh.next(); }

  /** The card that had the focus goes, so the focus goes to the heading. */
  protected afterDelete(): void {
    this.heading().nativeElement.focus();
    this.reload();
  }

  protected openCreateDialog(restoreFocus: boolean | string = true): void {
    const ref = this.dialog.open(CreateProjectDialogComponent, {
      disableClose: true,
      width: '500px',
      restoreFocus,
    });
    ref.afterClosed().subscribe((project: Project | undefined) => {
      if (project) this.router.navigate(['/projects', project.id]);
    });
  }
}
