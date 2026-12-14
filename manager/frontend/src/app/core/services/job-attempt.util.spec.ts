// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { attemptNote } from './job-attempt.util';

describe('attemptNote', () => {
  it('RT-9: says nothing for a job with no failures', () => {
    expect(attemptNote({ status: 'QUEUED', retry_count: 0, failed_on: [] })).toBeNull();
    expect(attemptNote({ status: 'QUEUED' })).toBeNull();
    expect(attemptNote({ status: 'QUEUED', failed_on: null })).toBeNull();
  });

  it('RT-9: names the machines in order and the retry number for a queued retry', () => {
    expect(attemptNote({ status: 'QUEUED', retry_count: 2, failed_on: ['node-a', 'node-b'] }))
      .toBe('Failed on node-a and node-b. Retry 2 of 2');
  });

  it('RT-9: shows the retry number only while the job is QUEUED or RENDERING', () => {
    const failed = { retry_count: 1, failed_on: ['node-a'] };
    expect(attemptNote({ status: 'RENDERING', ...failed })).toBe('Failed on node-a. Retry 1 of 2');
    expect(attemptNote({ status: 'DONE', ...failed })).toBe('Failed on node-a');
    expect(attemptNote({ status: 'ERROR', retry_count: 0, failed_on: ['node-a', 'node-b'] })).toBe('Failed on node-a and node-b');
  });

  it('RT-9: joins three names as "A, B and C", like the server', () => {
    expect(attemptNote({ status: 'DONE', retry_count: 3, failed_on: ['node-a', 'node-b', 'node-c'] }))
      .toBe('Failed on node-a, node-b and node-c');
  });

  it('RT-9: shows the retry number alone when the names are hidden (a worker request)', () => {
    expect(attemptNote({ status: 'QUEUED', retry_count: 1, failed_on: null })).toBe('Retry 1 of 2');
  });
});
