// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Worker, WorkerRunningJob } from '../../core/services/worker.service';
import { deviceRows, jobText } from './machine-devices.util';
import { makeCard, makeStatus, makeWorker } from './worker-cards.fixtures';

const A = 'pci:0000:01:00.0';
const B = 'pci:0000:02:00.0';

function job(id: number, patch: Partial<WorkerRunningJob> = {}): WorkerRunningJob {
  return { id, project_id: 'p1', project_name: 'Harbour', estimated_percent: 40, is_render: true, piece: 'Frame 7', ...patch };
}
/** `[name, text]` of each row. */
function shown(patch: Partial<Worker>): string[][] {
  return deviceRows(makeWorker(patch)).map(row => [row.name, row.text]);
}
const two = (a: object = {}, b: object = {}) =>
  [makeCard({ key: A, name: 'One', ...a }), makeCard({ key: B, name: 'Two', ...b })];

describe('The rows of a machine (#878)', () => {
  const texts: [string, Partial<WorkerRunningJob>, string][] = [
    ['a frame of the project', {}, 'Harbour, frame 7'],
    ['a tile', { piece: 'Tile 1, 2' }, 'Harbour, tile 1, 2'],
    ['a shot keeps its own name', { piece: 'SH010 to SH030' }, 'Harbour, SH010 to SH030'],
    ['an image of its own', { piece: null }, 'Harbour'],
    ['a manager that does not send the piece', { piece: undefined }, 'Harbour'],
    ['work that is no render', { piece: 'Memory test', is_render: false }, 'Harbour, memory test'],
    ['the same without a name', { piece: null, is_render: false }, 'other work for Harbour'],
  ];
  for (const [what, patch, expected] of texts) {
    it(`#878: names ${what}`, () => expect(jobText(job(1, patch))).toBe(expected));
  }

  it('#878: each card shows the job it holds, by its id, and the rest is on the processor', () => {
    expect(shown({
      status: 'RENDERING', running_jobs: [job(5), job(6, { piece: 'Frame 8' }), job(7, { piece: 'Frame 9' })],
      card_status: makeStatus({ method: 'cpu_gpu', cards: two({ job_id: 6 }, { job_id: 5 }) }),
    })).toEqual([['One', 'Harbour, frame 8'], ['Two', 'Harbour, frame 7'], ['Processor', 'Harbour, frame 9']]);
  });

  it('#893: two cards of the same name show their addresses, busy or not', () => {
    const cards = two({ name: 'RTX 5080', job_id: 6 }, { name: 'RTX 5080' });
    expect(shown({ status: 'RENDERING', running_jobs: [job(6)], card_status: makeStatus({ cards }) }))
      .toEqual([['RTX 5080 (PCI 01:00.0)', 'Harbour, frame 7'], ['RTX 5080 (PCI 02:00.0)', 'nothing to do']]);
  });

  it('#878: a card report that is behind: an ended job shows nothing', () => {
    expect(shown({ running_jobs: [], card_status: makeStatus({ cards: two({ job_id: 6 }) }) }))
      .toEqual([['One', 'nothing to do'], ['Two', 'nothing to do']]);
  });

  it('#878: a new job is on the only free card, and on no named one when it may be either', () => {
    const running = { status: 'RENDERING' as const, running_jobs: [job(5)] };
    expect(shown({ ...running, card_status: makeStatus({ cards: two({}, { ticked: false, state: 'unticked' }) }) }))
      .toEqual([['One', 'Harbour, frame 7'], ['Two', 'not used by Sethlans']]);
    expect(shown({ ...running, card_status: makeStatus({ cards: two() }) }))
      .toEqual([['One', 'nothing to do'], ['Two', 'nothing to do'], ['Graphics card', 'Harbour, frame 7']]);
  });

  it('#916: two jobs on two equal cards are each on the card of their claim, before the cards report them', () => {
    const cards = two({ name: 'RTX 5080' }, { name: 'RTX 5080' });
    const running_jobs = [job(5, { card_keys: [B] }), job(6, { card_keys: [A], piece: 'Frame 8' })];
    const expected = [['RTX 5080 (PCI 01:00.0)', 'Harbour, frame 8'], ['RTX 5080 (PCI 02:00.0)', 'Harbour, frame 7']];
    expect(shown({ status: 'RENDERING', running_jobs, card_status: makeStatus({ cards }) })).toEqual(expected);
    // A report that is behind: the first card still names the job that is now on the second one.
    cards[0].job_id = 5;
    expect(shown({ status: 'RENDERING', running_jobs, card_status: makeStatus({ cards }) })).toEqual(expected);
  });

  it('#916: the next job of a card takes its row while the last one is still sent, whatever the card reports', () => {
    const rows = (first: string[] | null, second: string[] | null, reported: number): string[][] => shown({
      // In the order of the claims: a picture that is tried again keeps its lower id.
      status: 'RENDERING', running_jobs: [job(6, { card_keys: first }), job(5, { card_keys: second, piece: 'Frame 8' })],
      card_status: makeStatus({ method: 'cpu_gpu', cards: two({ job_id: reported }) }),
    });
    const next = [['One', 'Harbour, frame 8'], ['Two', 'nothing to do']];
    expect(rows([A], [A], 6)).toEqual(next);
    expect(rows(null, [A], 6)).toEqual(next);
    expect(rows([A], null, 5)).toEqual(next);
    expect(rows([], [], 0)).toEqual([['One', 'nothing to do'], ['Two', 'nothing to do'], ['Processor', 'Harbour, frame 8']]);
  });

  it('#916: a job whose card is not known, or gone, keeps its own row; one on several cards is on each', () => {
    const rows = (card_keys: string[] | null, method: 'gpu' | 'cpu_gpu' = 'gpu'): string[][] => shown({
      status: 'RENDERING', running_jobs: [job(5, { card_keys })], card_status: makeStatus({ method, cards: two() }),
    });
    const free = [['One', 'nothing to do'], ['Two', 'nothing to do']];
    expect(rows(null)).toEqual([...free, ['Graphics card', 'Harbour, frame 7']]);
    expect(rows(['pci:0000:09:00.0'], 'cpu_gpu')).toEqual([...free, ['Graphics card', 'Harbour, frame 7']]);
    expect(rows([], 'cpu_gpu')).toEqual([...free, ['Processor', 'Harbour, frame 7']]);
    expect(rows([A, B])).toEqual([['One', 'Harbour, frame 7'], ['Two', 'Harbour, frame 7']]);
  });

  it('#878: a new job that may be on a card or on the processor is on neither until the machine reports it', () => {
    const where = (method: 'cpu' | 'cpu_gpu', unreal: boolean, card: object = {}): string[] => shown({
      status: 'RENDERING', running_jobs: [job(5)], unreal_capabilities: { enabled: unreal },
      card_status: makeStatus({ method, cards: [makeCard({ name: 'One', ...card })] }),
    })[1];
    expect(where('cpu_gpu', false)).toEqual(['Not reported yet', 'Harbour, frame 7']);
    expect(where('cpu', true)).toEqual(['Not reported yet', 'Harbour, frame 7']);
    expect(where('cpu', false)).toEqual(['Processor', 'Harbour, frame 7']);
    expect(where('cpu_gpu', false, { ticked: false, state: 'unticked' })).toEqual(['Processor', 'Harbour, frame 7']);
  });

  const idle: [Worker['status'], string][] = [
    ['IDLE', 'nothing to do'], ['IN_USE', 'starts when nobody uses it'], ['OUTSIDE_HOURS', 'starts in its hours'],
    ['PAUSED', 'starts when somebody resumes it'], ['DISABLED', ''], ['OFFLINE', ''],
  ];
  for (const [status, text] of idle) {
    it(`#878: a free card of a machine that is ${status}`, () => {
      expect(shown({ status })).toEqual([['NVIDIA GeForce RTX 5090', text]]);
    });
  }

  it('#878: what is wrong with a card is said in the words of its state, and coloured', () => {
    const rows = deviceRows(makeWorker({ card_status: makeStatus({ cards: two({ state: 'lost' }, { state: 'unknown' }) }) }));
    expect(rows.map(row => [row.text, row.tone])).toEqual([['Missing', 'bad'], ['Cannot be checked right now', 'hold']]);
  });

  it('#878: with the processor as the method, its row says that the machine renders there', () => {
    const card_status = makeStatus({ method: 'cpu', cards: [makeCard({ name: 'One' })] });
    expect(shown({ card_status })).toEqual([['One', 'not used, the processor renders'], ['Processor', 'nothing to do']]);
    expect(shown({ card_status, unreal_capabilities: { enabled: true } })[0]).toEqual(['One', 'nothing to do']);
  });

  it('#878: a machine without cards has one row, also when it only named one', () => {
    expect(shown({ card_status: makeStatus({ cards: [] }) })).toEqual([['Processor only', 'nothing to do']]);
    expect(shown({ card_status: null, gpu_name: 'GTX 1080' })).toEqual([['GTX 1080', 'nothing to do']]);
    expect(shown({ card_status: null, gpu_name: '', status: 'RENDERING', running_jobs: [job(5)] }))
      .toEqual([['Processor only', 'Harbour, frame 7']]);
  });

  it('#878: an offline machine shows no render as if it went on', () => {
    expect(shown({
      status: 'OFFLINE', running_jobs: [job(5)], card_status: makeStatus({ cards: [makeCard({ name: 'One', job_id: 5 })] }),
    })).toEqual([['One', '']]);
  });
});
