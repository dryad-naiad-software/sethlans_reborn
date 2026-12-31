// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { HistoryEntry } from '../../core/services/render-history.service';
import { entry } from './history-page.harness.spec';
import { projectChoices, renderText, resultText, tookText } from './history-text.util';

describe('The words of a try (#885)', () => {
  const results: [Partial<HistoryEntry>, string][] = [
    [{}, 'Done'], [{ result: 'failed', tried_again: false }, 'Failed'], [{ result: 'failed', tried_again: true }, 'Failed, tried again'],
    [{ result: 'handed_back' }, 'Handed back'], [{ result: 'canceled' }, 'Canceled'],
  ];
  for (const [patch, text] of results) it(`#885: says ${text}`, () => expect(resultText(entry(1, patch))).toBe(text));

  it('#885: a single image has only its name', () => {
    expect([renderText(entry(12)), renderText(entry(1, { piece: null }))]).toEqual(['Walk, Frame 12', 'Walk']);
  });

  it('#885: takes the time the machine reported, else the time from start to end', () => {
    expect([65, null, 0, 4800].map(render_time_seconds => tookText(entry(1, { render_time_seconds }))))
      .toEqual(['1 min 5 s', '2 min 0 s', '1 s', '1 h 20 min']);
  });

  it('#885: names the owner only where two projects have one name', () => {
    const projects = [['1', 'Harbour', 'ana'], ['2', 'Kitchen', 'ana'], ['3', 'Harbour', 'ben'], ['4', 'Harbour', null]] as const;
    expect(projectChoices(projects.map(([id, name, owner_username]) => ({ id, name, owner_username }))).map(({ label }) => label))
      .toEqual(['Harbour (ana)', 'Kitchen', 'Harbour (ben)', 'Harbour']);
  });
});
