// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { ActivatedRoute, provideRouter } from '@angular/router';
import { NEVER, Subject, of } from 'rxjs';
import { ManagerSummaryService } from '../../core/services/manager-summary.service';
import { ManagerVersionService } from '../../core/services/manager-version.service';
import { Worker, WorkerService } from '../../core/services/worker.service';
import { WorkerListComponent } from './worker-list.component';

/** The Machines page over a stand-in for the server, for the specs. */
export class MachinesPage {
  readonly list$ = new Subject<Worker[]>();
  readonly service: jasmine.SpyObj<WorkerService> = jasmine.createSpyObj('WorkerService', [
    'pollList', 'list', 'dismissCardAlert', 'sendCardChoice', 'withdrawCardChoice', 'accept', 'disable', 'remove', 'revokeToken',
  ]);
  readonly fixture: ComponentFixture<WorkerListComponent>;
  readonly el: HTMLElement;

  constructor(fragment: string | null = null) {
    this.service.pollList.and.returnValue(this.list$);
    TestBed.configureTestingModule({
      imports: [WorkerListComponent, NoopAnimationsModule],
      providers: [
        provideRouter([]),
        { provide: ActivatedRoute, useValue: { snapshot: { fragment } } },
        { provide: WorkerService, useValue: this.service },
        { provide: ManagerVersionService, useValue: { version: () => of('0.2.0') } },
        { provide: ManagerSummaryService, useValue: { get: () => NEVER } },
      ],
    });
    this.fixture = TestBed.createComponent(WorkerListComponent);
    this.el = this.fixture.nativeElement;
    this.fixture.detectChanges();
  }

  poll(...workers: Worker[]): void {
    this.list$.next(workers);
    this.fixture.detectChanges();
  }

  /** The refresh fails; the next one tries again. */
  failPoll(): void {
    this.service.pollList.calls.mostRecent().args[0]!(new Error('manager down'));
    this.fixture.detectChanges();
  }

  find<T extends HTMLElement>(selector: string): T | null { return this.el.querySelector<T>(selector); }

  texts(selector: string): string[] {
    return Array.from(this.el.querySelectorAll(selector)).map(one => one.textContent!.replace(/\s+/g, ' ').trim());
  }

  click(selector: string, index = 0): void {
    this.el.querySelectorAll<HTMLElement>(selector)[index].click();
    this.fixture.detectChanges();
  }

  /** The entries of a machine's opened menu by their text. */
  openMenu(index = 0): Map<string, HTMLElement> {
    this.click('.more-button', index);
    const items = document.querySelectorAll<HTMLElement>('.mat-mdc-menu-panel [mat-menu-item]');
    return new Map(Array.from(items).map(item => [item.textContent!.trim(), item]));
  }
}
