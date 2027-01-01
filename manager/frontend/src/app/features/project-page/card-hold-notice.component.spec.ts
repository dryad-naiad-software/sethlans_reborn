// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ADMIN_USER, PERSON_USER } from '../../core/services/auth.fixtures';
import { UserInfo } from '../../core/services/auth.service';
import { CardHold } from '../../core/services/unreal-measurement.model';
import { ProjectPage, UNREAL } from '../projects/project-detail.harness.spec';
import { refusal } from './fake-api.fixtures';

const HOLD: CardHold = { asset_id: 5, name: 'Film v2', since: '2026-01-01T00:00:00Z', reason: 'Stopped: ask an admin to let it go on.' };
const RELEASED = 'This version goes on. Restart the worker.';

function held(holds: CardHold[] | null): object {
  return { ...UNREAL, unreal_measurement: { held_pending: 0, held_failed: 0, held_none: 0, keys: [], card_holds: holds } };
}

function pageOf(user: UserInfo): ProjectPage { return new ProjectPage([], [], held([HOLD]), user); }

describe('A version that stopped graphics cards (#785)', () => {
  it('everybody reads which version waits and why; only an admin has the button', () => {
    const person = pageOf(PERSON_USER);
    expect(person.text('app-card-hold-notice strong')).toBe('Film v2');
    expect(person.text('app-card-hold-notice p')).toBe('Stopped: ask an admin to let it go on.');
    expect(person.find('app-card-hold-notice button')).toBeNull();
  });

  it('an admin lets it go on: the page says what is left to do, and the notice goes', () => {
    const page = pageOf(ADMIN_USER);
    expect(page.text('app-card-hold-notice button')).toBe('Let it go on');
    expect(page.find('app-card-hold-notice button')!.getAttribute('aria-label')).toBe('Let it go on: Film v2');
    page.api.answers['assets/5/release-hold/'] = { detail: RELEASED };
    page.api.answers['projects/p1/'] = { ...page.api.answers['projects/p1/'] as object, ...held([]) };
    page.api.since();
    page.find('app-card-hold-notice button')!.focus();
    page.click('app-card-hold-notice button');
    expect(page.api.since()).toEqual(['POST assets/5/release-hold/', 'GET projects/p1/', 'GET projects/p1/renders/?limit=26']);
    expect(document.body.textContent).toContain(RELEASED);
    expect(page.find('app-card-hold-notice')).toBeNull();
    expect(document.activeElement).toBe(page.find('h1'));
  });

  it('a refusal is said, and the page is read again', () => {
    const page = pageOf(ADMIN_USER);
    page.api.answers['assets/5/release-hold/'] = refusal(409, { error: 'This version is not stopped.' });
    page.api.since();
    page.click('app-card-hold-notice button');
    expect(document.body.textContent).toContain('This version is not stopped.');
    expect(page.api.since()).toContain('GET projects/p1/');
    expect(page.find<HTMLButtonElement>('app-card-hold-notice button')!.disabled).toBeFalse();
  });
});
