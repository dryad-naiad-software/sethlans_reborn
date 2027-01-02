// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { alertDetail, alertName } from './alert-text.util';
import { AdminNotification } from './notification.service';

const alert = (patch: Partial<AdminNotification>): AdminNotification => ({
  id: 1, kind: 'disk_low', message: '', worker_name: '', user_name: '', previous_name: null, link: '',
  worker_uuid: null, created_at: new Date(2026, 11, 12, 9, 12).toISOString(), acknowledged_at: null,
  acknowledged: false, ...patch,
});

describe('alert texts', () => {
  const now = new Date(2026, 11, 30);

  it('#932: a full disk has a title and the sentence of the manager', () => {
    const full = alert({ message: 'Little room.' });
    expect([alertName(full), alertDetail(full, now)]).toEqual(['Disk nearly full', 'Little room.']);
  });

  it('many wrong codes at sign-in name the account apart from what happened', () => {
    const guessing = alert({ kind: 'sign_in_guessing', user_name: 'sam', message: 'sam: many wrong codes.' });
    expect([alertName(guessing), alertDetail(guessing, now)]).toEqual(['sam', 'many wrong codes after the right password']);
  });

  it('#932: a replaced certificate says since when', () => {
    const changed = alert({ kind: 'certificate_changed', message: 'Another one.' });
    expect([alertName(changed), alertDetail(changed, now)])
      .toEqual(['Certificate replaced', 'Dec 12, 09:12: Another one.']);
  });
});
