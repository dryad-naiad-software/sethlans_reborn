// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { HttpErrorResponse } from '@angular/common/http';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatDialog } from '@angular/material/dialog';
import { MatSnackBar } from '@angular/material/snack-bar';
import { of, throwError } from 'rxjs';
import { AuthService } from '../../core/services/auth.service';
import { WorkerBenchmarkItem, WorkerService } from '../../core/services/worker.service';
import { WorkerBenchmarksComponent } from './worker-benchmarks.component';
import { makeWorker } from './worker-cards.fixtures';

function item(o: Partial<WorkerBenchmarkItem>): WorkerBenchmarkItem {
  return {
    device_key: 'gpu0', device_name: 'RTX 5090', settings_reported: true, status: 'done', seconds: 2.08,
    relative: 1.0, backend: 'OPTIX', threads: null, blender_version: '4.5.3', measured_at: null, error: null, ...o,
  };
}

describe('WorkerBenchmarksComponent', () => {
  let service: jasmine.SpyObj<WorkerService>;
  let snack: jasmine.SpyObj<MatSnackBar>;
  let reloads: number;

  async function setup(display: WorkerBenchmarkItem[] | null, isAdmin = true): Promise<ComponentFixture<WorkerBenchmarksComponent>> {
    service = jasmine.createSpyObj('WorkerService', ['rerunBenchmarks']);
    snack = jasmine.createSpyObj('MatSnackBar', ['open']);
    await TestBed.configureTestingModule({
      imports: [WorkerBenchmarksComponent],
      providers: [
        { provide: WorkerService, useValue: service },
        { provide: MatSnackBar, useValue: snack },
        { provide: AuthService, useValue: { user: { username: 'admin', is_admin: isAdmin } } },
      ],
    }).compileComponents();
    const f = TestBed.createComponent(WorkerBenchmarksComponent);
    f.componentInstance.worker = makeWorker({ benchmark_display: display });
    reloads = 0;
    f.componentInstance.reload.subscribe(() => reloads++);
    f.detectChanges();
    return f;
  }

  function confirmWith(answer: boolean): void {
    spyOn(TestBed.inject(MatDialog), 'open').and.returnValue({ afterClosed: () => of(answer) } as never);
  }

  function lines(f: ComponentFixture<WorkerBenchmarksComponent>): string[] {
    return [...f.nativeElement.querySelectorAll('li')].map((e: Element) => e.textContent?.trim() ?? '');
  }

  it('BM-16 shows the fastest card with backend name, version and one-decimal seconds', async () => {
    const f = await setup([item({})]);
    expect(lines(f)).toEqual(['RTX 5090 (OptiX), Blender 4.5.3: 2.1 s (fastest)']);
  });

  it('BM-16 maps every backend to its display name', async () => {
    const names = ['OPTIX', 'CUDA', 'HIP', 'ONEAPI', 'METAL'];
    const f = await setup(names.map(b => item({ backend: b })));
    expect(lines(f).map(l => /\((.*?)\)/.exec(l)?.[1])).toEqual(['OptiX', 'CUDA', 'HIP', 'oneAPI', 'Metal']);
  });

  it('BM-16 shows the CPU with threads and how much slower it is', async () => {
    const f = await setup([item({
      device_key: 'cpu', device_name: 'CPU', backend: 'CPU', threads: 31, seconds: 87.76, relative: 2.04,
    })]);
    expect(lines(f)).toEqual(['CPU, 31 threads, Blender 4.5.3: 87.8 s (2.0x slower)']);
  });

  it('BM-16 treats a ratio that rounds to 1.0 as fastest', async () => {
    const f = await setup([item({ relative: 1.04 })]);
    expect(lines(f)[0]).toContain('(fastest)');
  });

  it('BM-16 says faster than every online machine for a ratio below 1', async () => {
    const f = await setup([item({ relative: 0.5 })]);
    expect(lines(f)[0]).toContain('(faster than every online machine)');
  });

  it('BM-16 shows a failed benchmark with its error and no Blender job', async () => {
    const f = await setup([item({ status: 'failed', seconds: null, relative: null, error: 'timeout' })]);
    expect(lines(f)).toEqual(['RTX 5090: benchmark failed: timeout; takes no Blender job']);
  });

  it('BM-16 shows a device with no row as not run yet', async () => {
    const f = await setup([item({ status: null, seconds: null, relative: null, backend: null })]);
    expect(lines(f)).toEqual(['RTX 5090: not run yet; takes no Blender job']);
  });

  it('BM-16 shows benchmark settings not reported when the worker sent none', async () => {
    const f = await setup([item({ settings_reported: false, status: null })]);
    expect(lines(f)).toEqual(['RTX 5090: benchmark settings not reported']);
  });

  it('BM-16 shows nothing when the display is null or empty', async () => {
    const f = await setup(null);
    expect(f.nativeElement.textContent.trim()).toBe('');
    f.componentInstance.worker = makeWorker({ benchmark_display: [] });
    f.detectChanges();
    expect(f.nativeElement.querySelector('button')).toBeNull();
  });

  it('BM-15 hides Run again from a non-admin', async () => {
    const f = await setup([item({})], false);
    expect(f.nativeElement.querySelector('.rerun-btn')).toBeNull();
  });

  it('BM-15 Run again confirms, then calls the service and reloads the list', async () => {
    const f = await setup([item({})]);
    confirmWith(true);
    service.rerunBenchmarks.and.returnValue(of({ benchmark_epoch: 1 }));
    f.nativeElement.querySelector('.rerun-btn').click();
    expect(service.rerunBenchmarks).toHaveBeenCalledWith(f.componentInstance.worker.uuid);
    expect(reloads).toBe(1);
  });

  it('BM-15 Run again does nothing when the confirm is declined', async () => {
    const f = await setup([item({})]);
    confirmWith(false);
    f.nativeElement.querySelector('.rerun-btn').click();
    expect(service.rerunBenchmarks).not.toHaveBeenCalled();
    expect(reloads).toBe(0);
  });

  it('BM-15 Run again shows the server text on a failure and does not reload', async () => {
    const f = await setup([item({})]);
    confirmWith(true);
    service.rerunBenchmarks.and.returnValue(throwError(() => new HttpErrorResponse({ status: 400, error: { detail: 'Bad.' } })));
    f.nativeElement.querySelector('.rerun-btn').click();
    expect(snack.open).toHaveBeenCalledWith('Bad.', 'Dismiss', { duration: 5000 });
    expect(reloads).toBe(0);
  });

  it('BM-15 Run again reloads the list when the worker is gone (404)', async () => {
    const f = await setup([item({})]);
    confirmWith(true);
    service.rerunBenchmarks.and.returnValue(throwError(() => new HttpErrorResponse({ status: 404, error: { detail: 'Not found.' } })));
    f.nativeElement.querySelector('.rerun-btn').click();
    expect(snack.open).toHaveBeenCalled();
    expect(reloads).toBe(1);
  });
});
