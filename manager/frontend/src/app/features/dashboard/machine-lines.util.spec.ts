// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Worker, WorkerRunningJob } from '../../core/services/worker.service';
import { machineLines } from './machine-lines.util';

const NOW = new Date(2026, 5, 15, 14, 0);
const report = (method: string, ...ticked: boolean[]) =>
  ({ schema: 1, method, cards: ticked.map((on, i) => ({ key: `c${i}`, state: 'ok', ticked: on })) });

function worker(id: number, name: string, status: string, patch: object = {}): Worker {
  return {
    id, uuid: `u${id}`, name, status, gpu_name: '', card_status: report('gpu', true),
    last_heartbeat: new Date(2026, 5, 15, 7, 55).toISOString(), ...patch,
  } as Worker;
}
const job = (project: string, is_render = true): WorkerRunningJob =>
  ({ id: 7, project_id: project, project_name: project, estimated_percent: null, is_render });

describe('The machines on Home (#863)', () => {
  it('#863: rendering ones first, each with what it does', () => {
    const lines = machineLines([
      worker(1, 'Old laptop', 'OFFLINE'), worker(2, 'Box', 'IDLE'), worker(3, 'Studio', 'IN_USE'),
      worker(4, 'Zeta', 'RENDERING', { running_jobs: [job('Kitchen'), job('Harbour')] }), worker(5, 'Attic', 'PENDING'),
    ], NOW);
    expect(lines.map(line => [line.name, line.state, line.tone, line.detail])).toEqual([
      ['Zeta', 'Rendering', 'run', 'Kitchen, Harbour'],
      ['Studio', 'In use', 'hold', 'someone is using it'],
      ['Box', 'Ready', 'dim', 'nothing to do'],
      ['Attic', 'Waiting for approval', 'hold', ''],
      ['Old laptop', 'Offline', 'bad', 'last seen 07:55'],
    ]);
  });

  const work: [string, WorkerRunningJob[], string, string, boolean][] = [
    ['two jobs of one project name it once', [job('Kitchen'), job('Kitchen')], 'Rendering', 'Kitchen', true],
    ['a test beside a render of the same project adds nothing', [job('Kitchen', false), job('Kitchen')], 'Rendering', 'Kitchen', true],
    ['a test beside a render of another project', [job('Kitchen', false), job('Harbour')],
      'Rendering', 'Harbour, other work for Kitchen', true],
    ['a test alone is not a render', [job('Kitchen', false)], 'Working', 'other work for Kitchen', false],
    ['nothing named yet', [], 'Rendering', '', true],
  ];
  for (const [what, running_jobs, state, detail, rendering] of work) {
    it(`#863: ${what}`, () => {
      const [line] = machineLines([worker(1, 'M', 'RENDERING', { running_jobs })]);
      expect([line.state, line.detail, line.rendering]).toEqual([state, detail, rendering]);
    });
  }

  const cards: [string, object, string][] = [
    ['counts the ticked cards', { card_status: report('gpu', true, true, false) }, '2 graphics cards'],
    ['says one', {}, '1 graphics card'],
    ['a machine that renders on its processor', { card_status: report('cpu', true) }, 'processor only'],
    ['a machine without a card', { card_status: report('gpu') }, 'processor only'],
    ['an older worker without a report', { card_status: null, gpu_name: 'Some card' }, 'Some card'],
  ];
  for (const [what, patch, expected] of cards) {
    it(`#863: ${what}`, () => {
      expect(machineLines([worker(1, 'M', 'IDLE', patch)])[0].cards).toBe(expected);
    });
  }
});
