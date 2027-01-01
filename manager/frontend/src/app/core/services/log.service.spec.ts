// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed, fakeAsync, tick } from '@angular/core/testing';
import { Subscription } from 'rxjs';
import { LOG_ANSWER_MS, LOG_REFRESH_MS, LogService } from './log.service';
import { MachineLog, MachineLogState } from './log.types';

const ADDRESS = '/api/heartbeat/m1/log/';
const ASKED = '2026-06-15T09:00:00Z';

function log(state: MachineLogState, patch: Partial<MachineLog> = {}): MachineLog {
  return { state, requested_at: null, received_at: null, cut: false, lines: [], ...patch };
}

describe('LogService (#895)', () => {
  let http: HttpTestingController;
  let states: string[];
  let failed: jasmine.Spy;
  let reading: Subscription;
  let visibility: jasmine.Spy;

  beforeEach(() => {
    visibility = spyOnProperty(document, 'visibilityState', 'get').and.returnValue('visible');
    TestBed.configureTestingModule({ providers: [provideHttpClient(), provideHttpClientTesting()] });
    http = TestBed.inject(HttpTestingController);
    states = [];
    failed = jasmine.createSpy('failed');
  });
  afterEach(() => http.verify({ ignoreCancelled: true }));

  /** The page is closed at the end, before the timers that are left would run. */
  const watching = (body: () => void): (() => void) => fakeAsync(() => {
    body();
    reading.unsubscribe();
  });

  function watch(): void {
    reading = TestBed.inject(LogService).watchMachine('m1', failed).subscribe(log => states.push(log === 'gone' ? log : log.state));
    tick();
  }
  const read = (answer: MachineLog): void => http.expectOne({ method: 'GET', url: ADDRESS }).flush(answer);
  const asked = (): void => http.expectOne({ method: 'POST', url: ADDRESS })
    .flush({ state: 'waiting', requested_at: ASKED }, { status: 202, statusText: 'Accepted' });
  function refused(status: number, body: object, headers = {}): void {
    http.expectOne({ method: 'POST', url: ADDRESS }).flush(body, { status, statusText: 'No', headers });
    tick();
  }

  it('#895: asks a machine, looks for its answer, and asks again after 10 seconds', watching(() => {
    watch();
    read(log('none'));
    tick();
    asked();
    tick(LOG_ANSWER_MS);
    read(log('waiting'));
    tick(LOG_ANSWER_MS);
    read(log('here'));
    expect(states).toEqual(['none', 'waiting', 'waiting', 'here']);
    tick(LOG_REFRESH_MS - 2 * LOG_ANSWER_MS);
    read(log('here'));
    tick();
    asked();
  }));

  it('#895: never asks a machine that has a request open, is offline or is too old', watching(() => {
    watch();
    for (const state of ['offline', 'too_old', 'waiting'] as const) {
      read(log(state));
      tick(state === 'waiting' ? LOG_ANSWER_MS : LOG_REFRESH_MS);
      http.expectNone({ method: 'POST' });
    }
    read(log('offline'));
    expect(failed).not.toHaveBeenCalled();
  }));

  it('#895: a refusal says that the machine is offline or too old, and is no failure', watching(() => {
    watch();
    read(log('here', { received_at: ASKED }));
    tick();
    refused(409, { code: 'offline' });
    expect(states).toEqual(['here', 'offline']);
    tick(LOG_REFRESH_MS);
    read(log('none'));
    tick();
    refused(409, { code: 'too_old' });
    expect([states[states.length - 1], failed.calls.count()]).toEqual(['too_old', 0]);
  }));

  it('#895: when somebody else just asked, waits as long as the manager says and tells nobody', watching(() => {
    watch();
    read(log('here'));
    tick();
    refused(429, {}, { 'Retry-After': '4' });
    tick(3_999);
    http.expectNone(ADDRESS);
    tick(1);
    asked();
    expect([states, failed.calls.count()]).toEqual([['here', 'waiting'], 0]);
  }));

  it('#895: a page opened again soon waits until the machine may be asked again', watching(() => {
    watch();
    read(log('none'));
    tick();
    asked();
    reading.unsubscribe();
    tick(3_000);
    watch();
    read(log('here'));
    tick(LOG_REFRESH_MS - 3_001);
    http.expectNone(ADDRESS);
    tick(1);
    asked();
    expect(states).toEqual(['none', 'waiting', 'here', 'waiting']);
  }));

  it('#895: asks nothing while the tab is hidden', watching(() => {
    watch();
    read(log('waiting'));
    const turn = (state: string): void => {
      visibility.and.returnValue(state);
      document.dispatchEvent(new Event('visibilitychange'));
    };
    turn('hidden');
    tick(5 * LOG_REFRESH_MS);
    http.expectNone(ADDRESS);
    turn('visible');
    tick();
    read(log('offline'));
    expect(states).toEqual(['waiting', 'offline']);
  }));

  it('#895: another refusal is a failure, and it tries again', watching(() => {
    watch();
    read(log('none'));
    tick();
    refused(500, {});
    expect(failed).toHaveBeenCalledTimes(1);
    tick(LOG_REFRESH_MS);
    read(log('offline'));
  }));

  it('#895: a machine that was removed while the manager did not answer is gone, and is not asked again', watching(() => {
    watch();
    http.expectOne(ADDRESS).flush({}, { status: 503, statusText: 'No' });
    tick(LOG_REFRESH_MS);
    http.expectOne(ADDRESS).flush({}, { status: 404, statusText: 'No' });
    expect([states, failed.calls.count(), reading.closed]).toEqual([['gone'], 1, true]);
  }));

  it('#895: a clock that was set back does not stop the asking', watching(() => {
    watch();
    read(log('none'));
    tick();
    asked();
    reading.unsubscribe();
    const now = Date.now();
    spyOn(Date, 'now').and.returnValue(now - 3_600_000);
    watch();
    read(log('here'));
    tick();
    asked();
    expect(states).toEqual(['none', 'waiting', 'here', 'waiting']);
  }));

  it("#895: reads the manager's log every 10 seconds", watching(() => {
    const times: string[] = [];
    reading = TestBed.inject(LogService).watchManager(failed).subscribe(({ read_at }) => times.push(read_at));
    tick();
    http.expectOne('/api/manager-log/').flush({ read_at: 'a', cut: false, lines: [] });
    tick(LOG_REFRESH_MS);
    http.expectOne('/api/manager-log/').flush({ read_at: 'b', cut: false, lines: [] });
    expect(times).toEqual(['a', 'b']);
  }));
});
