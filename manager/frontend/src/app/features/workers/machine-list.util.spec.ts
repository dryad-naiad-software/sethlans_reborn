// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Worker } from '../../core/services/worker.service';
import { machinesSentence, orderMachines } from './machine-list.util';
import { machineNotes } from './machine-notes.util';
import { makeAlert, makeCard, makeRequest, makeStatus, makeWorker } from './worker-cards.fixtures';
import { httpUrl, systemName, withAnswer } from './worker-row.util';
import { machineState } from './worker-status.util';

const NOW = new Date(2026, 5, 15, 14, 0);
const job = (id: number, is_render = true) =>
  ({ id, project_id: 'p', project_name: 'Harbour', estimated_percent: null, is_render });
const named = (name: string, patch: Partial<Worker> = {}): Worker => makeWorker({ uuid: name, name, ...patch });

describe('The Machines page in words (#878)', () => {
  const busy = named('a', {
    status: 'RENDERING', running_jobs: [job(1), job(2), job(3)],
    card_status: makeStatus({ method: 'cpu_gpu', cards: [makeCard({ job_id: 1 }), makeCard({ key: 'k2', job_id: 2 })] }),
  });
  const headlines: [string, Worker[], string][] = [
    ['what is online and renders', [busy, named('b'), named('c', { status: 'OFFLINE' })],
      '2 of 3 are online, 2 graphics cards and 1 processor are rendering.'],
    ['a machine that is off for Sethlans is not called offline', [named('a'), named('b', { status: 'DISABLED' })],
      '1 of 2 is online, 1 is off for Sethlans, nothing is rendering.'],
    ['a memory test is no render', [named('a', { status: 'RENDERING', running_jobs: [job(1, false)] })],
      '1 of 1 is online, nothing is rendering.'],
    ['what nobody knows the place of yet is not counted, nor called nothing', [named('a', {
      status: 'RENDERING', running_jobs: [job(1)], card_status: makeStatus({ method: 'cpu_gpu' }),
    })], '1 of 1 is online.'],
    ['a machine that waits does not count', [named('a', { approval: 'pending', status: 'PENDING' })], 'No machines yet.'],
  ];
  for (const [what, workers, expected] of headlines) {
    it(`#878: ${what}`, () => expect(machinesSentence(workers)).toBe(expected));
  }

  it('#878: an alert puts a machine first, but not while somebody works on the page', () => {
    const alerted = named('c', { card_status: makeStatus({ alerts: [makeAlert()] }) });
    const names = (keep: boolean, shown: Worker[]): string[] =>
      orderMachines(shown, [named('a'), named('b'), alerted], keep).map(worker => worker.name);
    expect(names(false, [named('a'), named('b'), named('c')])).toEqual(['c', 'a', 'b']);
    expect(names(true, [named('a'), named('b'), named('c')])).toEqual(['a', 'b', 'c']);
  });

  const states: [string, Partial<Worker>, string, string][] = [
    ['ready', { status: 'IDLE' }, 'Ready', 'go'],
    ['with something that is no render', { status: 'RENDERING', running_jobs: [job(1, false)] }, 'Working', 'run'],
    ['offline', { status: 'OFFLINE', last_heartbeat: new Date(2026, 5, 15, 7, 55).toISOString() }, 'Offline since 07:55', 'bad'],
    ['offline and never heard of', { status: 'OFFLINE', last_heartbeat: '' }, 'Offline', 'bad'],
    ['disabled', { status: 'DISABLED' }, 'Off for Sethlans', 'dim'],
  ];
  for (const [what, patch, text, tone] of states) {
    it(`#878: the state of a machine: ${what}`, () => {
      expect(machineState(makeWorker(patch), NOW)).toEqual({ text, tone } as ReturnType<typeof machineState>);
    });
  }

  it('#878: a closed card says in a line each what needs a look, and nothing when all is well', () => {
    const failed = { device_key: 'gpu0', device_name: 'RTX 5090', settings_reported: true, status: 'failed' as const, seconds: null,
      relative: null, backend: null, threads: null, blender_version: null, measured_at: null, error: null };
    expect(machineNotes(makeWorker())).toEqual([]);
    expect(machineNotes(makeWorker({
      card_status: makeStatus({ alerts: [makeAlert({ name: 'RX 7900 XT' }), makeAlert({ id: 'b' })], problem: 'No card can be used.' }),
      benchmark_display: [failed], card_choice_request: makeRequest(), version_status: 'different', software_version: '0.1.0',
    })).map(note => note.text)).toEqual([
      'Card missing: RX 7900 XT, and 1 more', 'No card can be used.', 'Speed test failed: RTX 5090',
      'A change of its graphics cards is waiting for the machine', 'Version 0.1.0 is not the manager\'s version',
    ]);
  });

  it('#893: the note names which of two equal cards the alert is about', () => {
    const cards = ['01', '02'].map(bus => makeCard({ key: `pci:0000:${bus}:00.0`, name: 'RTX 5080' }));
    const alerts = [makeAlert({ key: cards[1].key, name: 'RTX 5080' })];
    expect(machineNotes(makeWorker({ card_status: makeStatus({ cards, alerts }) }))[0].text).toContain('RTX 5080 (PCI 02:00.0)');
  });

  it('#863, #878: an answer without the renders keeps the known ones, also those of a machine that was off before', () => {
    const answer = (patch: Partial<Worker>): Worker => named('new name', { running_jobs: null, ...patch });
    const off = { disabled: true, status: 'DISABLED' as const };
    expect(withAnswer(named('a', { running_jobs: [job(1)] }), answer({})).running_jobs).toEqual([job(1)]);
    expect(withAnswer(named('a', { running_jobs: [job(1)], ...off }), answer(off)).running_jobs).toEqual([job(1)]);
  });

  it('#878: names the system in one word', () => {
    expect(['Windows 11', 'Linux 6.8.0-52-generic', 'Darwin 24.1.0', ''].map(systemName)).toEqual(['Windows', 'Linux', 'macOS', '']);
  });

  it('links only http(s) addresses', () => {
    expect(['https://10.0.0.5:7443/', 'javascript:alert(1)', 'nonsense', null].map(httpUrl))
      .toEqual(['https://10.0.0.5:7443/', null, null, null]);
  });
});
