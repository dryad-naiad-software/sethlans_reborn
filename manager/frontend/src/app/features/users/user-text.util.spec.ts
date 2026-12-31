// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { gbText, moveText, peopleSentence, scenesText, signUpText } from './user-text.util';
import { userRow } from './users.fixtures';

const GB = 1024 ** 3;

describe('texts of the Users page (#883)', () => {
  it('counts who has an account and who waits for one', () => {
    const waiting = userRow({ id: 3, state: 'pending' });
    expect(peopleSentence([userRow()])).toBe('1 person.');
    expect(peopleSentence([userRow({ id: 1 }), userRow({ id: 2, state: 'deactivated' }), waiting])).toBe('2 people, 1 waiting.');
  });

  it('never calls a small scene nothing', () => {
    expect([0, 1, 0.35 * GB, 3.24 * GB, 12 * GB, 1234.5 * GB].map(gbText))
      .toEqual(['0', 'under 0.01', '0.35', '3.2', '12', '1235']);
  });

  it('shows the scenes beside what the person may have; admins have no limit', () => {
    const row = userRow({ scene_bytes: 12 * GB });
    expect(scenesText(row, 50)).toBe('12 of 50 GB');
    expect(scenesText(row, null)).toBe('12 GB');
    expect(scenesText({ ...row, role: 'admin' }, 50)).toBe('12 GB, no limit');
  });

  it('says whether people can sign up and who lets them in', () => {
    const on = { signup_enabled: true, signup_needs_approval: true, user_scene_limit_gb: null };
    expect(signUpText(on)).toBe('People can sign up: on, you accept them.');
    expect(signUpText({ ...on, signup_needs_approval: false })).toContain('nobody has to accept them');
    expect(signUpText({ ...on, signup_enabled: false })).toBe('People can sign up: off.');
  });

  it('says how many projects move', () => {
    expect([0, 1, 3].map(moveText)).toEqual(['They have no projects.', '1 project moves to you.', '3 projects move to you.']);
  });
});
