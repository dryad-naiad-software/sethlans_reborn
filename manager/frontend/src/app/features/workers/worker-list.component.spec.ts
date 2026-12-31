// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { NEVER, Subject, of } from 'rxjs';
import { ManagerSummaryService } from '../../core/services/manager-summary.service';
import { WorkerListComponent } from './worker-list.component';
import { AuthService } from '../../core/services/auth.service';
import { ManagerVersionService } from '../../core/services/manager-version.service';
import { WorkerService, Worker } from '../../core/services/worker.service';
import { MatDialog } from '@angular/material/dialog';
import {
  HOSTILE_URL, makeAlert, makeCard, makeRequest, makeStatus, makeWorker,
} from './worker-cards.fixtures';

describe('WorkerListComponent', () => {
  let fixture: ComponentFixture<WorkerListComponent>;
  let list$: Subject<Worker[]>;
  let service: jasmine.SpyObj<WorkerService>;

  beforeEach(async () => {
    list$ = new Subject<Worker[]>();
    service = jasmine.createSpyObj('WorkerService', [
      'pollList', 'list', 'dismissCardAlert', 'accept', 'disable', 'enable', 'remove',
    ]);
    service.pollList.and.returnValue(list$.asObservable());
    await TestBed.configureTestingModule({
      imports: [WorkerListComponent, NoopAnimationsModule],
      providers: [
        { provide: WorkerService, useValue: service },
        { provide: ManagerVersionService, useValue: { version: () => of('0.2.0') } },
        { provide: ManagerSummaryService, useValue: { get: () => NEVER } },
        { provide: AuthService, useValue: { user: { username: 'admin', is_admin: true } } },
      ],
    }).compileComponents();
    fixture = TestBed.createComponent(WorkerListComponent);
    fixture.detectChanges();
  });

  function emit(workers: Worker[]): HTMLElement {
    list$.next(workers);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  function workerRows(el: HTMLElement): HTMLElement[] {
    return Array.from(el.querySelectorAll<HTMLElement>('tr.worker-row'));
  }

  it('marks a worker with an alert and not one without (AC-18)', () => {
    const el = emit([
      makeWorker({ id: 1, card_status: makeStatus({ alerts: [makeAlert(), makeAlert({ id: 'c'.repeat(32) })] }) }),
      makeWorker({ id: 2, hostname: 'render-02' }),
    ]);
    const [alerted, clean] = workerRows(el);
    expect(alerted.classList).toContain('card-alert-row');
    expect(alerted.querySelector('.card-alert-chip')!.textContent).toContain('Card alert (2)');
    expect(clean.classList).not.toContain('card-alert-row');
    expect(clean.querySelector('.card-alert-chip')).toBeNull();
    expect(alerted.querySelector('mat-chip-set')!.hasAttribute('aria-label')).toBeFalse();
  });

  it('shows "Change pending" only for a worker with a pending request (FR-CF-2)', () => {
    const el = emit([
      makeWorker({ id: 1, card_choice_request: makeRequest() }),
      makeWorker({ id: 2, card_choice_request: null }),
      makeWorker({ id: 3, card_choice_request: {} as Worker['card_choice_request'] }),
      makeWorker({ id: 4, card_choice_request: makeRequest(), card_status: makeStatus({ alerts: [makeAlert()] }) }),
    ]);
    const chips = workerRows(el).map(r =>
      Array.from(r.querySelectorAll('.card-chips mat-chip')).map(c => c.textContent!.trim()));
    expect(chips).toEqual([['Change pending'], [], [], ['Card alert (1)', 'Change pending']]);
  });

  it('shows the ticked card names, else gpu_name', () => {
    const el = emit([
      makeWorker({ id: 1, card_status: makeStatus({ cards: [makeCard({ name: 'RTX 5090' })] }) }),
      makeWorker({ id: 2, card_status: null, gpu_name: 'GTX 1080' }),
    ]);
    const texts = workerRows(el).map(r => r.querySelector('.gpu-text')!.textContent!.trim());
    expect(texts).toEqual(['RTX 5090', 'GTX 1080']);
  });

  it('expands a row to its cards panel and collapses it again', () => {
    const el = emit([makeWorker()]);
    expect(el.querySelector('app-worker-cards')).toBeNull();
    const toggle = el.querySelector<HTMLButtonElement>('button.expand-toggle')!;
    expect(toggle.getAttribute('aria-label')).toBe('Show graphics cards of render-01');
    toggle.click();
    fixture.detectChanges();
    expect(el.querySelector('app-worker-cards')).not.toBeNull();
    expect(toggle.getAttribute('aria-expanded')).toBe('true');
    expect(toggle.getAttribute('aria-label')).toBe('Hide graphics cards of render-01');
    expect(el.querySelector('#' + toggle.getAttribute('aria-controls'))!.contains(
      el.querySelector('app-worker-cards'))).toBeTrue();
    toggle.click();
    fixture.detectChanges();
    expect(el.querySelector('app-worker-cards')).toBeNull();
  });

  it('links only http(s) worker UI addresses', () => {
    const el = emit([
      makeWorker({ id: 1, ui_url: 'https://10.0.0.5:7443/' }),
      makeWorker({ id: 2, ui_url: HOSTILE_URL }),
    ]);
    const [good, bad] = workerRows(el);
    expect(good.querySelector('a')!.getAttribute('href')).toBe('https://10.0.0.5:7443/');
    expect(good.querySelector('a')!.getAttribute('aria-label')).toBe('Open the worker page of render-01');
    expect(bad.querySelector('a')).toBeNull();
    expect(bad.textContent).toContain('N/A');
  });

  it('shows the name with the hostname as a detail and the shown status as a chip', () => {
    const el = emit([makeWorker({ name: 'studio', hostname: 'render-01', status: 'OUTSIDE_HOURS' })]);
    const [row] = workerRows(el);
    expect(row.querySelector('.worker-name')!.textContent).toBe('studio');
    expect(row.querySelector('.worker-hostname')!.textContent).toBe('render-01');
    expect(row.querySelector('mat-chip.status-OUTSIDE_HOURS')!.textContent!.trim()).toBe('Outside its hours');
  });

  it('shows the verify code, the source address and the check line on pending rows only', () => {
    const el = emit([
      makeWorker({ id: 1, approval: 'pending', status: 'PENDING', verify_code: 'K3M9X2QZ', enroll_ip: '10.0.0.77' }),
      makeWorker({ id: 2 }),
    ]);
    const [pending, accepted] = workerRows(el);
    expect(pending.querySelector('.verify-code')!.textContent).toBe('K3M9X2QZ');
    expect(pending.querySelector('.enroll-ip')!.textContent).toBe('10.0.0.77');
    expect(pending.textContent).toContain(
      'Check that this code matches the one shown on the worker before you accept.');
    expect(pending.querySelector('button.accept-btn')).not.toBeNull();
    expect(accepted.querySelector('.pending-info')).toBeNull();
    expect(accepted.querySelector('button.accept-btn')).toBeNull();
    expect(accepted.querySelector('button.disable-btn')).not.toBeNull();
    expect(accepted.querySelector('button.remove-btn')).not.toBeNull();
  });

  it('offers Enable instead of Disable for a disabled worker', () => {
    const [row] = workerRows(emit([makeWorker({ disabled: true, status: 'DISABLED' })]));
    expect(row.querySelector('button.enable-btn')).not.toBeNull();
    expect(row.querySelector('button.disable-btn')).toBeNull();
  });

  it('confirms Accept, calls the uuid route and shows the answer on the row', () => {
    const open = spyOn(TestBed.inject(MatDialog), 'open').and.returnValue(
      { afterClosed: () => of(true) } as never);
    const pending = makeWorker({ approval: 'pending', status: 'PENDING' });
    service.accept.and.returnValue(of({ ...pending, approval: 'accepted', status: 'IDLE' }));
    const el = emit([pending]);
    el.querySelector<HTMLButtonElement>('button.accept-btn')!.click();
    fixture.detectChanges();
    expect(open).toHaveBeenCalledTimes(1);
    expect(service.accept).toHaveBeenCalledOnceWith(pending.uuid, pending.verify_code!);
    const [row] = workerRows(el);
    expect(row.querySelector('mat-chip.status-IDLE')).not.toBeNull();
    expect(row.querySelector('.pending-info')).toBeNull();
  });

  it('does nothing when the confirm dialog is cancelled', () => {
    spyOn(TestBed.inject(MatDialog), 'open').and.returnValue({ afterClosed: () => of(false) } as never);
    emit([makeWorker()]).querySelector<HTMLButtonElement>('button.disable-btn')!.click();
    expect(service.disable).not.toHaveBeenCalled();
  });

  it('removes the row after a confirmed Remove', () => {
    const open = spyOn(TestBed.inject(MatDialog), 'open').and.returnValue(
      { afterClosed: () => of(true) } as never);
    service.remove.and.returnValue(of(undefined));
    const el = emit([makeWorker({ id: 1 }), makeWorker({ id: 2, uuid: 'u2', name: 'two' })]);
    el.querySelector<HTMLButtonElement>('button.remove-btn')!.click();
    fixture.detectChanges();
    const data = open.calls.mostRecent().args[1]!.data as { message: string };
    expect(data.message).toContain('jobs go back to the queue');
    expect(data.message).not.toContain('next manager start');
    expect(workerRows(el).length).toBe(1);
    expect(workerRows(el)[0].querySelector('.worker-name')!.textContent).toBe('two');
  });

  it('tells for the local worker that Remove brings it back at the next manager start', () => {
    const open = spyOn(TestBed.inject(MatDialog), 'open').and.returnValue(
      { afterClosed: () => of(false) } as never);
    emit([makeWorker({ accepted_by: null, set_up_with_manager: true })]).querySelector<HTMLButtonElement>('button.remove-btn')!.click();
    const data = open.calls.mostRecent().args[1]!.data as { message: string };
    expect(data.message).toContain('comes back at the next manager start');
  });

  it('gives a migrated row (no accepter, not set up with the manager) no local-worker sentence', () => {
    const open = spyOn(TestBed.inject(MatDialog), 'open').and.returnValue(
      { afterClosed: () => of(false) } as never);
    emit([makeWorker({ accepted_by: null, accepted_at: null, set_up_with_manager: false })])
      .querySelector<HTMLButtonElement>('button.remove-btn')!.click();
    const data = open.calls.mostRecent().args[1]!.data as { message: string };
    expect(data.message).not.toContain('next manager start');
  });

  it('says a row set up with the manager was', () => {
    const el = emit([makeWorker({ set_up_with_manager: true }), makeWorker({ id: 2, uuid: 'u2' })]);
    const [a, b] = workerRows(el);
    expect(a.querySelector('.set-up-note')!.textContent).toContain('Set up with the manager');
    expect(b.querySelector('.set-up-note')).toBeNull();
  });

  it('shows the system an Unreal worker renders on, nothing when not said (#751)', () => {
    const el = emit([
      makeWorker({ id: 1, unreal_capabilities: { enabled: true, system: 'windows' } }),
      makeWorker({ id: 2, unreal_capabilities: { enabled: true, system: 'linux' } }),
      makeWorker({ id: 3, unreal_capabilities: { enabled: true, system: '' } }),
      makeWorker({ id: 4, unreal_capabilities: { enabled: true } }),
      makeWorker({ id: 5, unreal_capabilities: null }),
      makeWorker({ id: 6 }),
      makeWorker({ id: 7, unreal_capabilities: { enabled: false, system: 'windows' } }),
    ]);
    const texts = workerRows(el).map(r => r.querySelector('.unreal-system')?.textContent!.trim() ?? '');
    expect(texts).toEqual(['Unreal: Windows', 'Unreal: Linux', '', '', '', '', '']);
  });

  it('WM-ID-5: reload() loads the list once and replaces the rows', () => {
    emit([makeWorker({ id: 1, verify_code: 'OLDCODE1' })]);
    service.list.and.returnValue(of([makeWorker({ id: 1, verify_code: 'NEWCODE2' })]));
    fixture.componentInstance.reload();
    fixture.detectChanges();
    expect(fixture.componentInstance.workers[0].verify_code).toBe('NEWCODE2');
  });

  it('BM-16 keeps the benchmark lines when an action answer carries a null display', () => {
    const line = { device_key: 'cpu', device_name: 'CPU', settings_reported: true, status: null, seconds: null,
      relative: null, backend: null, threads: null, blender_version: null, measured_at: null, error: null };
    emit([makeWorker({ benchmark_display: [line] })]);
    fixture.componentInstance.applyWorker(makeWorker({ disabled: true, benchmark_display: null }));
    fixture.detectChanges();
    expect(fixture.componentInstance.workers[0].disabled).toBeTrue();
    expect(fixture.nativeElement.querySelector('.benchmark-lines li')).not.toBeNull();
  });

  it('#863: keeps what the machine works on when an action answer carries null for it, and takes a new list', () => {
    const running = [{ id: 7, project_id: 'p', project_name: 'Kitchen', estimated_percent: null, is_render: true }];
    emit([makeWorker({ running_jobs: running })]);
    fixture.componentInstance.applyWorker(makeWorker({ disabled: true, running_jobs: null }));
    expect(fixture.componentInstance.workers[0].running_jobs).toEqual(running);
    fixture.componentInstance.applyWorker(makeWorker({ running_jobs: [] }));
    expect(fixture.componentInstance.workers[0].running_jobs).toEqual([]);
  });
});
