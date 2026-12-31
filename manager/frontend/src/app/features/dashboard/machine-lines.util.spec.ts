// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Job } from '../../core/services/job.service';
import { CurrentRender } from '../../core/services/project.service';
import { Worker } from '../../core/services/worker.service';
import { projectRow } from '../../shared/project-card/project-card.fixtures';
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
/** Only an Unreal job names its project itself. */
const job = (machine: number, project: string | null, piece: Partial<Job> = {}) => ({
  id: 7, assigned_worker: machine, ...piece,
  asset: { name: 'the scene', ...(project && { project_details: { name: project } }) },
}) as Job;

describe('The machines on Home (#863)', () => {
  it('#863: rendering ones first, each with what it does', () => {
    const lines = machineLines({ workers: [
      worker(1, 'Old laptop', 'OFFLINE'), worker(2, 'Box', 'IDLE'), worker(3, 'Studio', 'IN_USE'),
      worker(4, 'Zeta', 'RENDERING'), worker(5, 'Attic', 'PENDING'),
    ], running: [job(4, 'Kitchen'), job(4, 'Kitchen'), job(4, 'Harbour'), job(9, 'Elsewhere')] }, [], NOW);
    expect(lines.map(line => [line.name, line.state, line.tone, line.detail])).toEqual([
      ['Zeta', 'Rendering', 'run', 'Kitchen, Harbour'],
      ['Studio', 'In use', 'hold', 'someone is using it'],
      ['Box', 'Free', 'dim', 'nothing to do'],
      ['Attic', 'Waiting for approval', 'hold', ''],
      ['Old laptop', 'Offline', 'bad', 'last seen 07:55'],
    ]);
  });

  const pieces: [string, Partial<Job>, Partial<CurrentRender>, string][] = [
    ['a frame', { animation: 3 }, { kind: 'animation', id: '3' }, 'Kitchen'],
    ['a tile', { tiled_job: 'uuid' }, { kind: 'tiled', id: 'uuid' }, 'Kitchen'],
    ['a single image', {}, { kind: 'single', id: '7' }, 'Kitchen'],
    ['a frame of another animation', { animation: 7 }, { kind: 'single', id: '7' }, 'the scene'],
  ];
  for (const [what, piece, render, expected] of pieces) {
    it(`#863: names the project of ${what}, else the scene`, () => {
      const farm = { workers: [worker(1, 'M', 'RENDERING')], running: [job(1, null, piece)] };
      expect(machineLines(farm, [projectRow('Kitchen', render)])[0].detail).toBe(expected);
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
      expect(machineLines({ workers: [worker(1, 'M', 'IDLE', patch)], running: [] }, [])[0].cards).toBe(expected);
    });
  }
});
