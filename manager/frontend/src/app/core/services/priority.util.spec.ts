// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { mayChangePriority, priorityField, priorityLabel, priorityOptionsFor } from './priority.util';

describe('priority.util (PR-7)', () => {
  it('names the four priorities and reads a missing one as Normal (PR-7)', () => {
    expect([0, 1, 2, 3].map(priorityLabel)).toEqual(['Low', 'Normal', 'High', 'Urgent']);
    expect(priorityLabel(undefined)).toBe('Normal');
  });

  it('leaves Normal out of a create request (PR-2)', () => {
    expect(priorityField(1)).toEqual({});
    expect(priorityField(undefined)).toEqual({});
    expect(priorityField(3)).toEqual({ priority: 3 });
    expect(priorityField(0)).toEqual({ priority: 0 });
  });
});

describe('priority by role (UR-WEB-6)', () => {
  it('UR-WEB-6: an admin may pick all four, a person only Low and Normal', () => {
    expect(priorityOptionsFor(true).map(o => o.label)).toEqual(['Low', 'Normal', 'High', 'Urgent']);
    expect(priorityOptionsFor(false).map(o => o.label)).toEqual(['Low', 'Normal']);
  });

  it('UR-WEB-6: a person has no priority action at High or Urgent; an admin always has', () => {
    expect([0, 1, 2, 3].map(p => mayChangePriority(false, p))).toEqual([true, true, false, false]);
    expect([0, 1, 2, 3].map(p => mayChangePriority(true, p))).toEqual([true, true, true, true]);
  });
});
