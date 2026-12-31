// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { WorkerBenchmarkItem } from '../../core/services/worker.service';
import { WorkerBenchmarksComponent } from './worker-benchmarks.component';
import { makeWorker } from './worker-cards.fixtures';

function item(o: Partial<WorkerBenchmarkItem>): WorkerBenchmarkItem {
  return {
    device_key: 'gpu0', device_name: 'RTX 5090', settings_reported: true, status: 'done', seconds: 2.08,
    relative: 1.0, backend: 'OPTIX', threads: null, blender_version: '4.5.3', measured_at: null, error: null, ...o,
  };
}

describe('WorkerBenchmarksComponent', () => {
  function setup(display: WorkerBenchmarkItem[] | null): ComponentFixture<WorkerBenchmarksComponent> {
    const f = TestBed.createComponent(WorkerBenchmarksComponent);
    f.componentRef.setInput('worker', makeWorker({ benchmark_display: display }));
    f.detectChanges();
    return f;
  }

  function lines(f: ComponentFixture<WorkerBenchmarksComponent>): string[] {
    return [...f.nativeElement.querySelectorAll('li')].map((e: Element) => e.textContent?.trim() ?? '');
  }

  it('BM-16 shows the fastest card with backend name, version and one-decimal seconds', () => {
    const f = setup([item({})]);
    expect(lines(f)).toEqual(['RTX 5090 (OptiX), Blender 4.5.3: 2.1 s (fastest)']);
  });

  it('BM-16 maps every backend to its display name', () => {
    const names = ['OPTIX', 'CUDA', 'HIP', 'ONEAPI', 'METAL'];
    const f = setup(names.map(b => item({ backend: b })));
    expect(lines(f).map(l => /\((.*?)\)/.exec(l)?.[1])).toEqual(['OptiX', 'CUDA', 'HIP', 'oneAPI', 'Metal']);
  });

  it('BM-16 shows the CPU with threads and how much slower it is', () => {
    const f = setup([item({
      device_key: 'cpu', device_name: 'CPU', backend: 'CPU', threads: 31, seconds: 87.76, relative: 2.04,
    })]);
    expect(lines(f)).toEqual(['CPU, 31 threads, Blender 4.5.3: 87.8 s (2.0x slower)']);
  });

  it('BM-16 treats a ratio that rounds to 1.0 as fastest', () => {
    const f = setup([item({ relative: 1.04 })]);
    expect(lines(f)[0]).toContain('(fastest)');
  });

  it('BM-16 says faster than every online machine for a ratio below 1', () => {
    const f = setup([item({ relative: 0.5 })]);
    expect(lines(f)[0]).toContain('(faster than every online machine)');
  });

  it('BM-16 shows a failed benchmark with its error and no Blender job', () => {
    const f = setup([item({ status: 'failed', seconds: null, relative: null, error: 'timeout' })]);
    expect(lines(f)).toEqual(['RTX 5090: speed test failed: timeout; takes no Blender renders']);
  });

  it('BM-16 shows a device with no row as not run yet', () => {
    const f = setup([item({ status: null, seconds: null, relative: null, backend: null })]);
    expect(lines(f)).toEqual(['RTX 5090: not run yet; takes no Blender renders']);
  });

  it('BM-16 shows benchmark settings not reported when the worker sent none', () => {
    const f = setup([item({ settings_reported: false, status: null })]);
    expect(lines(f)).toEqual(['RTX 5090: speed test settings not reported']);
  });

  it('BM-16 shows nothing when the display is null or empty', () => {
    for (const display of [null, []]) {
      expect(setup(display).nativeElement.textContent.trim()).toBe('');
    }
  });
});
