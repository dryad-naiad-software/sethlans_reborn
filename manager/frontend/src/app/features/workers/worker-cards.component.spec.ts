// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { WorkerCardsComponent } from './worker-cards.component';
import { WorkerRunningJob, WorkerService, Worker } from '../../core/services/worker.service';
import { CardEntry, CardStatus } from '../../core/services/worker-cards.model';
import {
  HOSTILE_TEXT, HOSTILE_URL, makeAlert, makeCard, makeStatus, makeWorker,
} from './worker-cards.fixtures';

const NOT_REPORTED = 'This machine has not reported its graphics cards yet.';

describe('WorkerCardsComponent', () => {
  let fixture: ComponentFixture<WorkerCardsComponent>;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [WorkerCardsComponent],
      providers: [{ provide: WorkerService, useValue: jasmine.createSpyObj('WorkerService', ['dismissCardAlert']) }],
    }).compileComponents();
  });

  function render(worker: Worker): HTMLElement {
    fixture = TestBed.createComponent(WorkerCardsComponent);
    fixture.componentRef.setInput('worker', worker);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  it('says the cards are not reported for null and for {}', () => {
    for (const status of [null, {} as CardStatus, makeStatus({ schema: 2 })]) {
      const el = render(makeWorker({ card_status: status }));
      expect(el.querySelector('.read-only')!.textContent).toContain(NOT_REPORTED);
      expect(el.querySelector('button.change')).toBeNull();
      expect(el.querySelector('table.cards')).toBeNull();
    }
  });

  it('shows each card with name, address, tick, state and note', () => {
    const el = render(makeWorker({ card_status: makeStatus({ cards: [
      makeCard({ note: 'Blender not checked yet' }),
      makeCard({ key: 'pci:0000:02:00.0', name: 'RX 7900 XT', ticked: false, state: 'unticked' }),
      makeCard({ key: 'pci:0000:03:00.0', name: 'RX 7900 XTX', state: 'lost' }),
    ] }) }));
    const rows = el.querySelectorAll('tr.card');
    expect(rows.length).toBe(3);
    expect(rows[0].querySelector('.card-name')!.textContent).toContain('NVIDIA GeForce RTX 5090');
    expect(rows[0].querySelector('.card-address')!.textContent).toContain('PCI 01:00.0');
    expect(rows[0].querySelector('.card-ticked')!.textContent).toContain('Yes');
    expect(rows[0].querySelector('.card-note')!.textContent).toContain('Blender not checked yet');
    expect(rows[1].querySelector('.card-ticked')!.textContent).toContain('No');
    expect(rows[1].querySelector('.card-state')!.textContent).toContain('Not used');
    expect(rows[2].querySelector('.card-state')!.textContent).toContain('Missing');
    expect(rows[2].querySelector('.card-state')!.classList).toContain('tone-bad');
  });

  it('shows the job holding each card, Blender or Unreal, and nothing when free (FR-PC-MGR-4)', () => {
    const el = render(makeWorker({ card_status: makeStatus({ cards: [
      makeCard({ job_id: 12, renderer: 'BLENDER' }),
      makeCard({ key: 'pci:0000:02:00.0', job_id: 345, renderer: 'UNREAL' }),
      makeCard({ key: 'pci:0000:03:00.0', job_id: null, renderer: null }),
      makeCard({ key: 'pci:0000:04:00.0' }),
    ] }) }));
    const jobs = Array.from(el.querySelectorAll('tr.card .card-job')).map(td => td.textContent!.trim());
    expect(jobs).toEqual(['Render 12 (Blender)', 'Render 345 (Unreal)', '', '']);
    expect(el.querySelector('table.cards thead')!.textContent).toContain('Renders');
  });

  it('#902: says what a card renders in the words of its machine when they are known', () => {
    const el = render(makeWorker({
      running_jobs: [{ id: 12, project_name: 'Lighthouse', piece: 'Frame 8', is_render: true } as WorkerRunningJob],
      card_status: makeStatus({ cards: [makeCard({ job_id: 12, renderer: 'BLENDER' })] }),
    }));
    expect(el.querySelector('tr.card .card-job')!.textContent!.trim()).toBe('Lighthouse, frame 8');
  });

  it('#916: says the same as the rows of the machine while the report of the cards is behind', () => {
    const [A, B, C] = ['pci:0000:01:00.0', 'pci:0000:02:00.0', 'pci:0000:03:00.0'];
    const job = (id: number, key: string) =>
      ({ id, project_name: 'Lighthouse', piece: `Frame ${id}`, is_render: true, card_keys: [key] }) as WorkerRunningJob;
    const el = render(makeWorker({
      running_jobs: [job(5, B), job(6, A)],
      card_status: makeStatus({ cards: [
        makeCard({ key: A, job_id: 5, renderer: 'BLENDER' }), makeCard({ key: B }),
        makeCard({ key: C, job_id: 6, renderer: 'BLENDER' }),
      ] }),
    }));
    const texts = Array.from(el.querySelectorAll('tr.card .card-job')).map(td => td.textContent!.trim());
    expect(texts).toEqual(['Lighthouse, frame 6', 'Lighthouse, frame 5', '']);
  });

  it('shows the screen marks of each card (FR-CS-4)', () => {
    const { screen, primary_screen, ...absent } = makeCard({ key: 'pci:0000:05:00.0' });
    const el = render(makeWorker({ card_status: makeStatus({ cards: [
      makeCard({ screen: true, primary_screen: true }),
      makeCard({ key: 'pci:0000:02:00.0', screen: true, primary_screen: false }),
      makeCard({ key: 'pci:0000:03:00.0', screen: true, primary_screen: null }),
      makeCard({ key: 'pci:0000:04:00.0', screen: null, primary_screen: null }),
      absent as CardEntry,
      makeCard({ key: 'pci:0000:06:00.0', screen: false, primary_screen: false }),
    ] }) }));
    expect(screen).toBeNull();
    expect(primary_screen).toBeNull();
    const marks = Array.from(el.querySelectorAll('tr.card .card-screen')).map(td =>
      Array.from(td.querySelectorAll('.screen-mark')).map(s => s.textContent!.trim()));
    expect(marks).toEqual([
      ['Drives a screen', 'Main screen'], ['Drives a screen'], ['Drives a screen'],
      ['Screen: unknown'], ['Screen: unknown'], [],
    ]);
    const cells = el.querySelectorAll('tr.card .card-screen');
    expect(cells[0].textContent!.trim()).toBe('Drives a screen, Main screen');
    expect(cells[1].textContent!.trim()).toBe('Drives a screen');
    expect(cells[5].textContent!.trim()).toBe('');
  });

  it('shows the screen warning from the worker once and adds none of its own', () => {
    const text = 'NVIDIA GeForce RTX 5090 (PCI 01:00.0) is ticked and drives the main screen; rendering can slow it.';
    const el = render(makeWorker({ card_status: makeStatus({
      cards: [makeCard({ screen: true, primary_screen: true })],
      warnings: [{ code: 'ticked_drives_screen', key: 'pci:0000:01:00.0', text }],
    }) }));
    const warnings = el.querySelectorAll('.warning');
    expect(warnings.length).toBe(1);
    expect(warnings[0].textContent).toContain(text);
    expect(el.textContent!.split('is ticked and drives').length - 1).toBe(1);
    expect(render(makeWorker({ card_status: makeStatus({
      cards: [makeCard({ screen: true, primary_screen: true })],
    }) })).querySelector('.warning')).toBeNull();
  });

  it('shows the problem, warnings, notices and the rebuild wait', () => {
    const el = render(makeWorker({ card_status: makeStatus({
      problem: 'None of the ticked graphics cards can be used.',
      rebuild_waiting: true,
      warnings: [{ code: 'engine_not_tied', key: null, text: 'Eevee may use another card.' }],
      notices: [{ kind: 'card_new', key: 'pci:0000:04:00.0', name: 'RX 7800 XT' }],
    }) }));
    expect(el.querySelector('.problem')!.textContent).toContain('None of the ticked graphics cards can be used.');
    expect(el.querySelector('.warning')!.textContent).toContain('Eevee may use another card.');
    expect(el.querySelector('.notice')!.textContent).toContain('New card found: RX 7800 XT');
    expect(el.querySelector('.rebuild-waiting')!.textContent)
      .toContain('Waiting for running renders on the graphics cards to finish before using the new card list.');
  });

  it('hides the problem and the rebuild wait when absent', () => {
    const el = render(makeWorker());
    expect(el.querySelector('.problem')).toBeNull();
    expect(el.querySelector('.rebuild-waiting')).toBeNull();
  });

  it('passes the alerts and dismissals to the alerts child', () => {
    const alert = makeAlert();
    const el = render(makeWorker({
      card_status: makeStatus({ alerts: [alert] }), card_alert_dismissals: [alert.id],
    }));
    expect(el.querySelector('app-worker-card-alerts .alert')).not.toBeNull();
    expect(el.querySelector('.dismissal-sent')).not.toBeNull();
  });

  it('keeps hostile card text as text and builds no link from it', () => {
    const el = render(makeWorker({ card_status: makeStatus({
      problem: HOSTILE_TEXT,
      cards: [makeCard({ name: HOSTILE_TEXT, note: HOSTILE_URL })],
      warnings: [{ code: 'x', key: null, text: HOSTILE_TEXT }],
      notices: [{ kind: 'card_gone', key: 'pci:0000:05:00.0', name: HOSTILE_URL }],
      alerts: [makeAlert({ name: HOSTILE_TEXT, detail: HOSTILE_URL })],
    }) }));
    expect(el.querySelector('img')).toBeNull();
    expect(el.querySelector('a')).toBeNull();
    expect(el.querySelector('.card-name')!.textContent).toContain(HOSTILE_TEXT);
    expect(el.querySelector('.problem')!.textContent).toContain(HOSTILE_TEXT);
    expect(el.innerHTML).not.toContain('href="javascript');
  });
});
