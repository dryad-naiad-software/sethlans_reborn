// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { Observable, Subject, of } from 'rxjs';
import { ProjectService } from '../../core/services/project.service';
import { HistoryEntry, HistoryPage, HistoryQuery, RenderHistoryService } from '../../core/services/render-history.service';
import { WorkerService } from '../../core/services/worker.service';
import { HistoryPageComponent } from './history-page.component';

export const SINCE = '2026-06-08T12:00:00Z';

export function entry(id: number, patch: Partial<HistoryEntry> = {}): HistoryEntry {
  return {
    id, project: 'p1', project_name: 'Harbour', render_kind: 'animation', render: '3', render_name: 'Walk', job: id,
    piece: `Frame ${id}`, thumbnail: null, result: 'done', tried_again: null, renderer: 'BLENDER',
    started_at: '2026-06-15T09:00:00Z', ended_at: '2026-06-15T09:02:00Z', render_time_seconds: 65, machine: 'Workstation 1',
    rendered_on: 'Radeon RX 7900 XT', rendered_on_unknown: null, ...patch,
  };
}
export const answer = (results: HistoryEntry[], next: string | null = null): HistoryPage => ({ since: SINCE, kept_days: 90, next, results });

/** The History page over a stand-in for the server, for the specs. */
export class HistoryHarness {
  readonly list = jasmine.createSpy<(query: HistoryQuery) => Observable<HistoryPage>>('list')
    .and.returnValue(of(answer([entry(2), entry(1)])));
  /** What the page would ask for now to see whether there is something newer, and the answers to it. */
  newer!: () => HistoryQuery | null;
  readonly looked = new Subject<HistoryPage>();
  router!: RouterTestingHarness;
  el!: HTMLElement;

  constructor() {
    const look = (query: () => HistoryQuery | null): Observable<HistoryPage> => {
      this.newer = query;
      return this.looked;
    };
    TestBed.configureTestingModule({
      providers: [
        provideRouter([{ path: 'history', component: HistoryPageComponent }]),
        { provide: RenderHistoryService, useValue: { list: this.list, look } },
        { provide: ProjectService, useValue: { list: () => of([{ id: 'p2', name: 'Kitchen' }, { id: 'p1', name: 'Harbour' }]) } },
        { provide: WorkerService, useValue: { list: () => of([
          { uuid: 'm1', name: 'Workstation 1', approval: 'accepted' }, { uuid: 'm2', name: 'Newcomer', approval: 'pending' }]) } },
      ],
    });
  }

  async open(query = ''): Promise<void> {
    this.router = await RouterTestingHarness.create(`/history${query}`);
    this.el = this.router.routeNativeElement!;
  }
  async settle(): Promise<void> {
    await this.router.fixture.whenStable();
    this.router.detectChanges();
  }
  /** The focus counts only in the document. */
  async press(selector: string): Promise<void> {
    document.body.append(this.el);
    this.button(selector)!.focus();
    this.button(selector)!.click();
    await this.settle();
  }
  async choose(name: string, value: string): Promise<void> {
    const select = this.el.querySelector<HTMLSelectElement>(`[data-name=${name}]`)!;
    select.value = value;
    select.dispatchEvent(new Event('change'));
    await this.settle();
  }
  /** Something newer ended. */
  find(newest: HistoryEntry): void {
    this.newer();
    this.looked.next(answer([newest]));
    this.router.detectChanges();
  }
  last(): HistoryQuery { return this.list.calls.mostRecent().args[0]; }
  text(selector: string): string { return (this.el.querySelector(selector)?.textContent ?? '').replace(/\s+/g, ' ').trim(); }
  whats(): string[] { return Array.from(this.el.querySelectorAll('.what .more')).map(what => what.textContent!); }
  button(selector: string): HTMLButtonElement | null { return this.el.querySelector(selector); }
  options(name: string): string[] { return Array.from(this.el.querySelectorAll(`[data-name=${name}] option`)).map(o => o.textContent!); }
}
