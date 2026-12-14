// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { mapJobToRow } from './project-jobs-table.util';
import { makeJob } from './project-jobs-table.fixtures';

describe('mapJobToRow project pause (PP-6)', () => {
  it('PP-6: a QUEUED job of a paused project shows "paused (project)"', () => {
    const row = mapJobToRow(makeJob({ status: 'QUEUED', project_paused: true }));
    expect(row.status).toBe('QUEUED');
    expect(row.statusText).toBe('paused (project)');
  });

  it('PP-6: a job paused on its own keeps PAUSED when its project is paused too', () => {
    const row = mapJobToRow(makeJob({ status: 'QUEUED', is_paused: true, project_paused: true }));
    expect(row.status).toBe('PAUSED');
    expect(row.statusText).toBeNull();
  });

  it('PP-6: a running or plain queued job shows its status unchanged', () => {
    expect(mapJobToRow(makeJob({ status: 'RENDERING', project_paused: true })).statusText).toBeNull();
    expect(mapJobToRow(makeJob({ status: 'QUEUED', project_paused: false })).statusText).toBeNull();
    expect(mapJobToRow(makeJob({ status: 'QUEUED' })).statusText).toBeNull();
  });
});
