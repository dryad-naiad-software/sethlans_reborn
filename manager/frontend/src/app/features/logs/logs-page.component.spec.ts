// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Location } from '@angular/common';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { Observable, Subject, of } from 'rxjs';
import { LogService } from '../../core/services/log.service';
import { LogLevel, LogLine, MachineLog, ManagerLog } from '../../core/services/log.types';
import { WorkerService } from '../../core/services/worker.service';
import { LATE_MS, LogsPageComponent } from './logs-page.component';

const M1 = '0b0e7a52-6a0c-4f6e-9d43-0c2f7f3b1a11';
const M2 = '0b0e7a52-6a0c-4f6e-9d43-0c2f7f3b1a22';
const HOSTILE = '<img src=x onerror="window.__xss=1">';

const line = (text: string, level: LogLevel | null = 'INFO'): LogLine => ({ at: '2026-06-15T09:00:00Z', level, text });
const many = (from: number, count = 200): LogLine[] => Array.from({ length: count }, (_, i) => line(`Line ${from + i}`));

describe('The Logs page (#895)', () => {
  let router: RouterTestingHarness;
  let el: HTMLElement;
  let manager: Subject<ManagerLog>;
  let machine: Subject<MachineLog | 'gone'>;
  let watched: string[];
  let fail: (error: unknown) => void;

  beforeEach(() => {
    manager = new Subject();
    machine = new Subject();
    watched = [];
    const watch = <T>(name: string, source: () => Observable<T>, failed: (error: unknown) => void): Observable<T> => {
      watched.push(name);
      fail = error => { failed(error); router.detectChanges(); };
      return source();
    };
    TestBed.configureTestingModule({
      providers: [
        provideRouter([{ path: 'logs', component: LogsPageComponent }]),
        { provide: LogService, useValue: {
          watchManager: (failed: () => void) => watch('manager', () => manager, failed),
          watchMachine: (uuid: string, failed: () => void) => watch(uuid, () => machine, failed),
        } },
        { provide: WorkerService, useValue: { list: () => of([
          { uuid: M2, name: 'Workstation 2', approval: 'accepted' }, { uuid: M1, name: 'Render box', approval: 'accepted' },
          { uuid: 'm3', name: 'Newcomer', approval: 'pending' }]) } },
      ],
    });
  });
  afterEach(() => { getSelection()?.removeAllRanges(); el.remove(); });

  async function open(query = ''): Promise<void> {
    router = await RouterTestingHarness.create(`/logs${query}`);
    el = router.routeNativeElement!;
    document.body.append(el);
  }
  async function settle(): Promise<void> {
    await router.fixture.whenStable();
    router.detectChanges();
  }
  function managerSends(lines: LogLine[], cut = true): void {
    manager.next({ read_at: '2026-06-15T09:00:00Z', cut, lines });
    router.detectChanges();
  }
  function machineSends(patch: Partial<MachineLog>): void {
    machine.next({ state: 'here', requested_at: null, received_at: null, cut: false, lines: [], ...patch });
    router.detectChanges();
  }
  const text = (selector: string): string => (el.querySelector(selector)?.textContent ?? '').replace(/\s+/g, ' ').trim();
  const texts = (): string[] => Array.from(el.querySelectorAll('.text')).map(one => one.textContent!);
  const button = (selector: string): HTMLButtonElement | null => el.querySelector(selector);
  const box = (): HTMLElement => el.querySelector('.box')!;
  const atEnd = (): boolean => box().scrollHeight - box().scrollTop - box().clientHeight < 2;
  function scrollTo(top: number): void {
    box().scrollTop = top;
    box().dispatchEvent(new Event('scroll'));
  }
  async function press(selector: string): Promise<void> {
    button(selector)!.focus();
    button(selector)!.click();
    await settle();
  }
  async function choose(name: string, value: string): Promise<void> {
    const select = el.querySelector<HTMLSelectElement>(`[data-name=${name}]`)!;
    select.value = value;
    select.dispatchEvent(new Event('change'));
    await settle();
  }

  it("#895: opens the manager's log at its end, warnings and errors also in words, the text only as text", async () => {
    await open();
    expect(el.querySelector('mat-spinner')).not.toBeNull();
    managerSends([...many(1), line('Disk is almost full', 'WARNING'), line(HOSTILE, 'ERROR')]);
    expect(watched).toEqual(['manager']);
    expect(Array.from(el.querySelectorAll('[data-name=machine] option')).map(one => one.textContent)).toEqual(['Manager', 'Render box', 'Workstation 2']);
    expect([text('.warning .level'), text('.error .level'), text('.error .text')]).toEqual(['Warning', 'Error', HOSTILE]);
    expect(el.querySelector('.box img')).toBeNull();
    expect(text('.count')).toContain('The newest 202 lines, as of ');
    expect(atEnd()).toBeTrue();
    expect(box().closest('[aria-live], [role=log], [role=status]')).toBeNull();
  });

  it('#895: follows the end only while the reader is there; else a button brings the new lines', async () => {
    await open();
    managerSends(many(1));
    managerSends(many(11));
    expect([texts()[0], atEnd()]).toEqual(['Line 11', true]);
    scrollTo(300);
    managerSends(many(21));
    expect([texts()[0], box().scrollTop]).toEqual(['Line 11', 300]);
    await press('.show-new');
    expect([texts()[0], atEnd(), button('.show-new'), document.activeElement]).toEqual(['Line 21', true, null, box()]);
  });

  it('#895: selected text stays selected, and the lines go on once it is not', async () => {
    await open();
    managerSends(many(1));
    getSelection()!.selectAllChildren(el.querySelector('li:last-child .text')!);
    managerSends(many(11));
    expect([getSelection()!.toString(), button('.show-new') !== null]).toEqual(['Line 200', true]);
    getSelection()!.removeAllRanges();
    managerSends(many(21));
    expect([texts()[0], atEnd(), button('.show-new')]).toEqual(['Line 21', true, null]);
  });

  it('#895: new lines that do not match the choice offer nothing to a reader further up', async () => {
    await open('?show=errors');
    const errors = many(1).map(one => ({ ...one, level: 'ERROR' as const }));
    managerSends(errors);
    scrollTo(100);
    managerSends([...errors, line('All fine')]);
    expect([button('.show-new'), box().scrollTop, text('.count')]).toEqual([null, 100, jasmine.stringContaining('200 of the newest 201')]);
  });

  it('#895: what is chosen stands in the address and says once what it found', async () => {
    await open();
    managerSends([line('a'), line('b', 'WARNING'), line('c', 'ERROR')], false);
    await choose('show', 'warnings');
    expect([texts(), text('.cdk-visually-hidden')]).toEqual([['b', 'c'], '2 of 3 lines']);
    expect(TestBed.inject(Location).path()).toBe('/logs?show=warnings');
    managerSends([line('a'), line('c', 'ERROR')], false);
    expect(text('.cdk-visually-hidden')).toBe('2 of 3 lines');
    await choose('machine', M1);
    expect(manager.observed).toBeFalse();
    expect([watched, el.querySelector('.box'), TestBed.inject(Location).path()]).toEqual([['manager', M1], null, `/logs?show=warnings&machine=${M1}`]);
    machineSends({ received_at: '2026-06-15T09:00:00Z', lines: [line('x')] });
    expect(text('.box p')).toBe('No line matches.');
    expect(button('.download')!.getAttribute('aria-disabled')).toBe('true');
  });

  it('#895: opens the log of the machine in the address, and tells its states apart', async () => {
    await open(`?machine=${M1}`);
    expect(watched).toEqual([M1]);
    machineSends({ state: 'waiting', requested_at: '2026-06-15T09:00:00Z' });
    expect([text('.state'), el.querySelector('mat-spinner') !== null]).toEqual([jasmine.stringContaining('Waiting for this machine'), true]);
    machineSends({ state: 'too_old' });
    expect([text('.state'), el.querySelector('mat-spinner')]).toEqual(['Update Sethlans on this machine to see its log.', null]);
    machineSends({ state: 'offline', received_at: new Date(Date.now() - 3 * 3_600_000).toISOString(), lines: [line('last')] });
    expect([text('.state'), texts()]).toEqual(['This machine is offline. These are the last lines it sent.', ['last']]);
    expect(text('.count')).toContain('(3 h ago)');
  });

  it('#895: a machine that stops answering is late, one that is just asked again is not', async () => {
    const now = spyOn(Date, 'now').and.returnValue(1_000_000);
    await open(`?machine=${M1}`);
    const asked = { state: 'waiting', requested_at: '2026-06-15T09:00:10Z', received_at: '2026-06-15T09:00:00Z', lines: [line('x')] } as const;
    machineSends({ ...asked, lines: [...asked.lines] });
    expect(text('.state')).toBe('');
    now.and.returnValue(1_000_001 + LATE_MS);
    machineSends({ ...asked, lines: [...asked.lines] });
    expect(text('.state')).toBe('Waiting for this machine to send newer lines.');
    machineSends({ ...asked, state: 'here', lines: [...asked.lines] });
    expect(text('.state')).toBe('');
  });

  it('#895: Pause stops the asking and keeps the lines; Continue goes on', async () => {
    await open();
    managerSends([line('a')]);
    await press('.pause');
    expect([manager.observed, text('.state'), texts(), text('.pause')]).toEqual([false, 'Paused.', ['a'], 'Continue']);
    await press('.pause');
    managerSends([line('b')]);
    expect([text('.state'), texts(), document.activeElement]).toEqual(['', ['b'], button('.pause')]);
  });

  it('#895: a failed refresh keeps the lines and says so until the next one works', async () => {
    await open();
    managerSends([line('a')]);
    fail({ status: 503 });
    expect([text('.state'), texts()]).toEqual(['The log could not be read. Trying again. These lines are from before.', ['a']]);
    managerSends([line('a')]);
    expect(text('.state')).toBe('');
  });

  it('#895: says that a machine was removed, also after a failure, and leads to the manager', async () => {
    await open(`?machine=${M1}`);
    fail({ status: 503 });
    machine.next('gone');
    router.detectChanges();
    expect([text('.state'), el.querySelector('mat-spinner')]).toEqual(['This machine does not exist any more.', null]);
    await press('.show-manager');
    expect([watched, button('.show-manager'), document.activeElement]).toEqual([[M1, 'manager'], null, el.querySelector('h1')]);
  });

  it('#895: Download gives the lines shown', async () => {
    await open('?show=errors');
    managerSends([line('a'), line('b', 'ERROR')], false);
    let file!: Blob;
    spyOn(URL, 'createObjectURL').and.callFake(blob => { file = blob as Blob; return 'blob:x'; });
    let name = '';
    spyOn(HTMLAnchorElement.prototype, 'click').and.callFake(function (this: HTMLAnchorElement) { name = this.download; });
    button('.download')!.click();
    expect(name).toBe('manager-log.txt');
    expect(await file.text()).toBe('Log of manager\n1 of 2 lines, as of 2026-06-15T09:00:00Z\n\n2026-06-15T09:00:00Z ERROR b\n');
  });
});
